"""``[assistant]`` settings: the in-app AI assistant (roadmap 20.4).

The assistant is off until ``base_url`` names an OpenAI-compatible chat
completions endpoint (Ollama, vLLM, a llama.cpp server). The API key is
optional and read from ``STONKS_ASSISTANT_API_KEY`` only, never from TOML.

``models`` is the catalog of models a person may pick per message, and
``model`` names the default one (docs/assistant.md). Thinking is off unless
the setting or the message turns it on.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.assistant.briefings import BriefingSettings
from stonks.assistant.grounding import GroundingSettings
from stonks.assistant.tasks import TaskSettings

API_KEY_ENV = "STONKS_ASSISTANT_API_KEY"

Thinking = Literal["off", "on"]

#: A model id: short, lower case, safe in a URL and a JSON body.
MODEL_ID_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,39}$"


class AssistantModelSpec(BaseModel):
    """``[[assistant.models]]``: one model a person may choose in the chat."""

    model_config = ConfigDict(extra="forbid")

    #: The id a chat request names, e.g. ``gemma``.
    id: str = Field(pattern=MODEL_ID_PATTERN)
    #: What the chat shows, e.g. ``Gemma 4 12B``.
    label: str = Field(min_length=1, max_length=60)
    #: The model name the endpoint serves, e.g. ``gemma4:12b-it-q4_K_M``.
    model: str = Field(min_length=1, max_length=200)
    #: The model can think before it answers, and the endpoint can turn
    #: that on and off. A model without it ignores the thinking switch.
    supports_thinking: bool = False
    #: The model reads images.
    supports_vision: bool = False
    #: The official training cutoff, or None when the maker states none.
    #: The research loop runs only with a cutoff.
    cutoff: date | None = None
    #: One line the model picker shows under the name (from the 2026-12-06 eval).
    hint: str = Field(default="", max_length=120)


def _default_models() -> list[AssistantModelSpec]:
    return [
        AssistantModelSpec(
            id="gemma",
            label="Gemma 4 12B",
            model="gemma4:12b-it-q4_K_M",
            supports_thinking=True,
            supports_vision=True,
            # The Gemma 4 model card: pre-training data up to January 2025.
            cutoff=date(2025, 1, 31),
            hint="Quickest to answer and best at reading charts",
        ),
        AssistantModelSpec(
            id="qwen",
            label="Qwen3.5 9B",
            model="qwen3.5:9b-q4_K_M",
            supports_thinking=True,
            supports_vision=True,
            cutoff=None,  # Qwen states no official cutoff
            hint="Lighter on the GPU and writes faster once it starts",
        ),
        AssistantModelSpec(
            id="qwen4",
            label="Qwen4 35B-A3B",
            # Strata's Compact pack, a mixture of experts model
            # (docs/operations.md#strata); Ollama does not serve it
            model="qwen4-35b-a3b-compact",
            supports_thinking=True,
            supports_vision=False,  # Strata can read pictures with --vision on
            cutoff=None,  # Qwen states no official cutoff
            hint="Mixture of experts on Strata, best with thinking on",
        ),
    ]


class AssistantEnvelope(BaseModel):
    """``[assistant.envelope]``: what the assistant may do with orders.

    The assistant never places an order. With ``order_tools`` on it may
    create order drafts inside these limits, which a person approves in the
    web app with a fresh second factor. Off (the default) is research only:
    no order tool is offered at all."""

    model_config = ConfigDict(extra="forbid")

    order_tools: bool = False
    #: Tickers a draft may name; None allows any known instrument.
    allowed_tickers: list[str] | None = None
    max_order_notional: float | None = Field(default=5_000.0, gt=0)
    max_day_notional: float | None = Field(default=20_000.0, gt=0)
    #: How far a limit price may sit from the latest close, as a fraction.
    price_band: float = Field(default=0.05, gt=0, le=0.5)
    #: How long a draft stays approvable.
    draft_ttl_minutes: float = Field(default=24 * 60, gt=0)
    #: Writes (drafts, research jobs) per person: a burst above either rate
    #: freezes the assistant for ``freeze_minutes``.
    max_writes_per_minute: int = Field(default=5, ge=1)
    max_writes_per_hour: int = Field(default=40, ge=1)
    freeze_minutes: float = Field(default=60.0, gt=0)
    #: The currency the notional caps are in; a draft in another currency is
    #: converted at a dated FX rate (CHAT-SAFE-23).
    cap_currency: str = Field(default="EUR", min_length=3, max_length=3)
    #: Suggested orders for LIVE portfolios (CHAT-SAFE-32). Off until the
    #: chat's first soak period ends: drafts go to PAPER portfolios only. An
    #: admin ends the soak period by turning this on with a reason (a console
    #: settings override, so the change and its reason are audited).
    live_suggestions: bool = False


#: Survival tests the research loop may run. Each judges only the validation
#: window or the run's own trials, so the model's training cutoff check on
#: the validation window covers all of its evidence. Walk-forward, CPCV and
#: the permutation tests score folds across the whole window, which may lie
#: before the cutoff, so they are left out.
CUTOFF_SAFE_TESTS: frozenset[str] = frozenset(
    {
        "oos",
        "deflated_sharpe",
        "pbo",
        "period_stability",
        "perturbation",
        "runs_test",
        "forecast_skill",
        "lookahead",
    }
)


class ModelSlotSettings(BaseModel):
    """``[assistant.slot]``: the one model slot (docs/assistant.md, Model
    switching). Only one model fits the GPU, so the slot loads and unloads
    models one at a time, with a time bound on every step, and turns wait
    for it in one first-in, first-out queue (CHAT-MODEL-1, -6, -25)."""

    model_config = ConfigDict(extra="forbid")

    #: ``auto``: manage loads when the endpoint is Ollama (it answers
    #: ``/api/version``); any other server is left to load on its own.
    #: ``off``: never load or unload, turns go straight to the endpoint.
    mode: Literal["auto", "off"] = "auto"
    #: Bounds of each step of a switch (CHAT-MODEL-6).
    probe_timeout_seconds: float = Field(default=3.0, gt=0, le=60)
    unload_timeout_seconds: float = Field(default=15.0, gt=0, le=300)
    #: How long a switch waits for the load. Past it the switch fails, but the
    #: load itself goes on (Ollama would abort it if the connection closed), so
    #: the next turn joins it (stonks.assistant.model_load).
    load_timeout_seconds: float = Field(default=240.0, gt=0, le=900)
    warmup_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    #: Picks of one person within this time merge into the last (CHAT-MODEL-10).
    debounce_seconds: float = Field(default=1.0, ge=0, le=10)
    #: Retries after the server stops answering, then the last one repeats
    #: while somebody waits (CHAT-MODEL-12).
    retry_seconds: list[float] = Field(
        default_factory=lambda: [5.0, 15.0, 30.0, 60.0], min_length=1
    )
    #: Stop retrying a switch after this long.
    retry_for_minutes: float = Field(default=10.0, gt=0, le=24 * 60)
    #: How long the list of installed models is reused (CHAT-MODEL-14).
    tags_cache_seconds: float = Field(default=60.0, ge=0, le=3600)
    #: Check free memory before a load (CHAT-MODEL-16). ``auto``: only when
    #: the endpoint runs on this machine (a loopback address).
    memory_check: Literal["auto", "on", "off"] = "auto"
    #: Free RAM a load needs on top of the model's size.
    memory_margin_gb: float = Field(default=2.0, ge=0, le=64)
    #: A model that failed to load is not tried again for this long (CHAT-MODEL-15).
    failed_load_cooldown_minutes: float = Field(default=10.0, ge=0, le=24 * 60)
    #: This many failed loads within ``failure_window_minutes`` pause
    #: switching for ``pause_minutes`` (CHAT-MODEL-17).
    pause_after_failures: int = Field(default=3, ge=1, le=100)
    failure_window_minutes: float = Field(default=10.0, gt=0, le=24 * 60)
    pause_minutes: float = Field(default=10.0, ge=0, le=24 * 60)
    #: Wait after unloading everything on out of memory, before the default loads.
    oom_settle_seconds: float = Field(default=10.0, ge=0, le=600)
    #: A load out of memory while other programs hold at least this much GPU
    #: memory is "the GPU is busy with another program" (CHAT-FAIL-22).
    gpu_busy_mb: int = Field(default=1536, ge=0, le=1_000_000)
    #: Then no load is tried for this long, and the chat counts down to it.
    gpu_busy_retry_seconds: float = Field(default=60.0, ge=0, le=3600)
    #: Read ``/api/ps`` again before a turn when the last read is older,
    #: since Ollama unloads an idle model by itself (OLLAMA_KEEP_ALIVE).
    refresh_after_seconds: float = Field(default=30.0, ge=0, le=3600)
    #: Loads the "usually about N s" estimate is the median of (CHAT-MODEL-4).
    estimate_loads: int = Field(default=10, ge=1, le=100)
    #: Fewer recorded loads than this: no estimate, "can take up to a minute".
    min_loads_for_estimate: int = Field(default=3, ge=1, le=100)
    #: A turn's length in the wait estimate before any turn was timed.
    default_turn_seconds: float = Field(default=30.0, gt=0, le=3600)
    #: More switches than this within ``busy_window_minutes`` warns (CHAT-MODEL-27).
    busy_switches: int = Field(default=6, ge=1, le=1000)
    busy_window_minutes: float = Field(default=10.0, gt=0, le=24 * 60)
    #: Warm a model on open only after the loaded one had no request this long.
    warm_idle_seconds: float = Field(default=60.0, ge=0, le=3600)
    #: The model server counts as down after failing probes this long (CHAT-MODEL-34).
    down_after_seconds: float = Field(default=120.0, gt=0, le=3600)


class AssistantResearch(BaseModel):
    """``[assistant.research]``: the AI research loop (roadmap 22.9).

    The assistant proposes hypotheses and runs lab trials under these
    budgets. It never registers or promotes a strategy. Models remember
    prices from before their training cutoff, so a proposal counts as
    evidence only when its validation window starts after ``model_cutoff``.
    Without a cutoff the loop does not run: it fails closed."""

    model_config = ConfigDict(extra="forbid")

    #: The configured model's training cutoff. None turns the loop off.
    model_cutoff: date | None = None
    #: Tuning trials one session may spend, summed over its proposals.
    max_trials: int = Field(default=200, ge=1, le=10_000)
    #: Proposals one session may make, rejected ones included.
    max_proposals: int = Field(default=10, ge=1, le=100)
    #: Compute one session may spend: the wall time of its lab runs times
    #: the lab's worker count, an upper bound on their CPU time.
    max_cpu_seconds: float = Field(default=3600.0, gt=0, le=7 * 24 * 3600)
    #: Tuning trials one proposal may ask for.
    max_budget_per_proposal: int = Field(default=50, ge=1, le=1_000)
    #: The survival suite of every research lab run (see CUTOFF_SAFE_TESTS).
    survival_tests: list[str] = Field(
        default_factory=lambda: ["oos", "lookahead", "deflated_sharpe", "pbo"], min_length=1
    )
    #: Shortest hypothesis and premortem a proposal may state (P1).
    min_hypothesis_chars: int = Field(default=40, ge=1, le=2_000)
    min_premortem_chars: int = Field(default=20, ge=1, le=2_000)

    @field_validator("model_cutoff", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("survival_tests")
    @classmethod
    def _cutoff_safe(cls, tests: list[str]) -> list[str]:
        unsafe = sorted(set(tests) - CUTOFF_SAFE_TESTS)
        if unsafe:
            raise ValueError(
                f"{unsafe} score data before the validation window, which may lie before "
                f"the model's cutoff; choose from {sorted(CUTOFF_SAFE_TESTS)}"
            )
        return tests

    @property
    def enabled(self) -> bool:
        return self.model_cutoff is not None


class AttachmentSettings(BaseModel):
    """``[assistant.attachments]``: files people attach in the chat."""

    model_config = ConfigDict(extra="forbid")

    #: Where files are stored, outside every served path. Relative paths
    #: are under the state file's folder.
    dir: Path = Path("data/assistant/attachments")
    #: The only attachment cap (CHAT-SAFE-20): no per-person totals.
    max_file_bytes: int = Field(default=50 * 1024 * 1024, ge=1024)
    max_files: int = Field(default=5, ge=1, le=20)
    max_image_side: int = Field(default=4096, ge=256, le=16384)
    max_video_seconds: int = Field(default=60, ge=1, le=3600)
    max_frames: int = Field(default=8, ge=1, le=32)
    #: Uploads stop while free disk is below this (text still sends).
    min_free_disk_mb: int = Field(default=2048, ge=0)
    #: Longest side of the copy the model sees.
    model_image_side: int = Field(default=1280, ge=256, le=4096)
    #: Decoding images larger than this is refused (pixels).
    max_pixels: int = Field(default=50_000_000, ge=1_000_000)
    #: PDF pages read as text (CHAT-ATT-18); later pages are left out with a note.
    max_pdf_pages: int = Field(default=50, ge=1, le=1000)
    #: CSV data rows the model sees (CHAT-ATT-17); every row is still counted.
    max_csv_rows: int = Field(default=200, ge=1, le=10_000)
    #: CSV columns the model sees; later columns are left out with a note.
    max_csv_columns: int = Field(default=50, ge=1, le=1000)
    #: OCR for scanned PDF pages: auto uses Tesseract when it is installed.
    ocr: Literal["auto", "off"] = "auto"
    #: How long OCR may take for one page.
    ocr_timeout_seconds: float = Field(default=30.0, gt=0, le=600)


class SamplingProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    top_p: float = Field(default=0.8, gt=0.0, le=1.0)
    top_k: int = Field(default=20, ge=1, le=1000)


class ModelProfile(BaseModel):
    """Sampling per model family, with thinking on and off (CHAT-PERF-9)."""

    model_config = ConfigDict(extra="forbid")

    thinking: SamplingProfile = Field(
        default_factory=lambda: SamplingProfile(temperature=0.6, top_p=0.95, top_k=20)
    )
    plain: SamplingProfile = Field(default_factory=SamplingProfile)


Capability = Literal["auto"] | bool


class AssistantConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Base URL of the chat completions API, e.g. ``http://127.0.0.1:11434/v1``
    #: for Ollama. None turns the assistant off.
    base_url: str | None = None
    #: auto: native Ollama when ``/api/version`` answers, else OpenAI-compatible.
    provider: Literal["auto", "ollama", "openai"] = "auto"
    #: The models a person may choose in the chat (CHAT-MODEL).
    models: list[AssistantModelSpec] = Field(default_factory=_default_models, min_length=1)
    #: The default model: an id from ``models`` or the name the endpoint
    #: serves. A name outside the catalog is sent as it is, as a model
    #: without a thinking switch or a cutoff.
    model: str = Field(default="gemma", min_length=1, max_length=200)
    #: Thinking before answering, unless a chat or a message asks otherwise
    #: (CHAT-THINK-1). ``thinking`` below is whether the model can think.
    thinking_default: Thinking = "off"
    #: Model calls per turn (each tool round is one step).
    max_steps: int = Field(default=8, ge=1, le=50)
    #: Tokens the model may write per call (the answer).
    max_tokens: int = Field(default=4096, ge=16, le=32768)
    #: Extra tokens for reasoning when Thinking is on (CHAT-PERF-5).
    reasoning_budget: int = Field(default=4096, ge=0, le=32768)
    #: Context window sent on every native call (CHAT-MEM-1: 32k floor).
    num_ctx: int = Field(default=32768, ge=2048, le=1_048_576)
    #: Exchanges whose session state (open, closed, holiday) each turn's
    #: context names (CHAT-MEM-9), as ticker suffixes (``US``, ``XETRA``).
    context_exchanges: list[str] = Field(
        default_factory=lambda: ["US", "XETRA", "LSE"], max_length=10
    )
    #: How long Ollama keeps the model loaded after a request. Sent on every
    #: Ollama request (native and OpenAI API). Owner decision 2026-12-21:
    #: an idle model frees its memory after 15 minutes.
    keep_alive: str = Field(default="15m", max_length=16)
    #: Deprecated alias of ``turn_deadline_seconds``.
    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    #: The three timeouts of every model call (CHAT-FAIL-15).
    connect_timeout_seconds: float = Field(default=3.0, gt=0, le=60)
    first_byte_timeout_seconds: float = Field(default=90.0, gt=0, le=900)
    idle_timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    #: Slow mode (CHAT-FAIL-19): with the model partly or wholly on the
    #: processor, the idle timeout between chunks is this many times longer.
    slow_mode_idle_factor: float = Field(default=3.0, ge=1, le=20)
    #: One turn ends within this, from its first token (CHAT-FAIL-1).
    turn_deadline_seconds: float = Field(default=300.0, gt=0, le=3600)
    #: The end of that time kept for the answer: tools stop before it, so a
    #: long turn still says what it found. Never more than a third of the turn.
    answer_reserve_seconds: float = Field(default=60.0, gt=0, le=1800)
    tool_timeout_seconds: float = Field(default=30.0, gt=0, le=3600)
    #: How long a confirm card or question stays answerable in place.
    structured_wait_seconds: float = Field(default=600.0, gt=0, le=86_400)
    #: Events of a finished run stay replayable this long (reconnects).
    reattach_window_seconds: float = Field(default=300.0, ge=10, le=86_400)
    #: After a chat's first answer the model names it (lowest priority).
    auto_titles: bool = True
    #: Rows a widget shows (CHAT-GENUI-5).
    widget_rows: int = Field(default=20, ge=1, le=500)
    vision: Capability = "auto"
    tools: Capability = "auto"
    thinking: Capability = "auto"
    #: Older Ollama servers parse tool calls of new models badly (CHAT-PERF-7):
    #: 0.32.1 carries the Qwen3.5 (0.17.6) and Gemma 4 tool-call fixes.
    min_ollama_version: str = "0.32.1"
    #: Messages waiting per conversation.
    queue_cap: int = Field(default=10, ge=1, le=100)
    #: Event streams one person may hold open.
    max_streams_per_user: int = Field(default=8, ge=1, le=100)
    #: Recently deleted keeps a chat this long before the purge.
    deleted_retention_days: int = Field(default=7, ge=0, le=365)
    #: Chats older than this are purged; 0 keeps them forever.
    retention_days: int = Field(default=180, ge=0, le=36_500)
    #: The model's training cutoff: answers about later dates are flagged.
    model_cutoff: date | None = None
    attachments: AttachmentSettings = Field(default_factory=AttachmentSettings)
    #: Sampling per model family (the part of the name before ``:``).
    profiles: dict[str, ModelProfile] = Field(default_factory=lambda: {"qwen3.5": ModelProfile()})
    #: Most recent messages of a conversation sent to the model.
    max_conversation_messages: int = Field(default=40, ge=2, le=500)
    #: Characters of one tool result fed back to the model.
    max_tool_result_chars: int = Field(default=8000, ge=200, le=200_000)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    #: Order drafts, rate limits and the research-only switch.
    envelope: AssistantEnvelope = Field(default_factory=AssistantEnvelope)
    #: The research loop: the model's cutoff and the budgets.
    research: AssistantResearch = Field(default_factory=AssistantResearch)
    #: The numeric grounding check on every reply (roadmap 23.8).
    grounding: GroundingSettings = Field(default_factory=GroundingSettings)
    #: Scheduled research-only briefings (roadmap 23.8), off by default.
    briefings: BriefingSettings = Field(default_factory=BriefingSettings)
    #: Questions people save and repeat on a schedule (CHAT-TASK).
    tasks: TaskSettings = Field(default_factory=TaskSettings)
    #: The one model slot: loads, unloads and the queue of turns.
    slot: ModelSlotSettings = Field(default_factory=ModelSlotSettings)
    #: An admin locked every chat to the default model (CHAT-MODEL-38).
    lock_to_default: bool = False
    #: False: thinking is off for every chat, whatever a message asks (CHAT-THINK-9).
    thinking_allowed: bool = True
    #: Longest a model may think in one call before it must answer (CHAT-THINK-4).
    think_timeout_seconds: float = Field(default=60.0, gt=0, le=3600)

    @field_validator("base_url", mode="before")
    @classmethod
    def _blank_url_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _unique_ids(self) -> AssistantConfig:
        ids = [m.id for m in self.models]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"model ids must be unique, repeated: {dupes}")
        return self

    @model_validator(mode="after")
    def _chat_floor(self) -> AssistantConfig:
        # CHAT-GRND-3: flag is the floor for chat turns.
        if self.grounding.mode == "off":
            raise ValueError("[assistant.grounding] mode 'off' is not allowed: use flag or rewrite")
        return self

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.base_url.strip())

    def find(self, model_id: str) -> AssistantModelSpec | None:
        """The catalog entry with this id (or, failing that, this served
        name), or None."""
        found = next((m for m in self.models if m.id == model_id), None)
        return found or next((m for m in self.models if m.model == model_id), None)

    @property
    def default_spec(self) -> AssistantModelSpec:
        """The default model. A name outside the catalog becomes a plain
        entry: no thinking switch, no vision, no cutoff."""
        found = self.find(self.model)
        if found is not None:
            return found
        return AssistantModelSpec.model_construct(
            id=self.model,
            label=self.model,
            model=self.model,
            supports_thinking=False,
            supports_vision=False,
            cutoff=None,
            hint="",
        )

    @property
    def model_name(self) -> str:
        """The name the endpoint serves for the default model."""
        return self.default_spec.model

    @property
    def thinking_on(self) -> bool:
        """Thinking for this config's model: asked for, allowed by the admin,
        not turned off as a capability and supported by the model."""
        return (
            self.thinking_allowed
            and self.thinking is not False
            and self.thinking_default == "on"
            and self.default_spec.supports_thinking
        )

    @property
    def call_max_tokens(self) -> int:
        """Tokens per model call: with thinking on, the answer's room plus the
        reasoning budget (CHAT-PERF-5), so thinking never eats the answer."""
        if self.thinking_on:
            return min(32768, self.max_tokens + self.reasoning_budget)
        return self.max_tokens

    def reserve_tokens(self, thinking: bool) -> int:
        """Context kept free for the model's reply (CHAT-MEM-2): the answer's
        room plus, with thinking on, the reasoning budget (CHAT-PERF-5)."""
        return self.max_tokens + (self.reasoning_budget if thinking else 0)

    def cutoff_for(self, model_id: str | None = None) -> date | None:
        """The training cutoff the research loop uses for a model.
        ``[assistant.research] model_cutoff``, when set, is the default
        model's; every other model uses its catalog cutoff."""
        spec = self.default_spec if model_id is None else self.find(model_id)
        if spec is None:
            raise UnknownModel(model_id or "", [m.id for m in self.models])
        if spec.id == self.default_spec.id and self.research.model_cutoff is not None:
            return self.research.model_cutoff
        return spec.cutoff

    def for_turn(
        self, model_id: str | None = None, thinking: bool | None = None
    ) -> AssistantConfig:
        """This config for one turn: ``model_id`` (a catalog id, None for the
        default) becomes the model, ``thinking`` (None for the setting)
        the switch, and the research cutoff is that model's.
        :class:`UnknownModel` for an id outside the catalog."""
        if model_id is not None and self.find(model_id) is None:
            raise UnknownModel(model_id, [m.id for m in self.models])
        if self.lock_to_default:  # CHAT-MODEL-38: an admin set one model for all
            model_id = None
        spec = self.default_spec if model_id is None else self.find(model_id)
        chosen = spec.model if spec is not None else self.model  # the served name
        cutoff = self.cutoff_for(model_id)
        update: dict[str, object] = {
            "model": chosen,
            "research": self.research.model_copy(update={"model_cutoff": cutoff}),
        }
        if thinking is not None:
            update["thinking_default"] = "on" if thinking else "off"
        return self.model_copy(update=update)

    @property
    def deadline_seconds(self) -> float:
        """The turn deadline (``timeout_seconds`` is its deprecated alias)."""
        return self.timeout_seconds or self.turn_deadline_seconds

    def profile(self, thinking: bool) -> SamplingProfile:
        """Sampling for the configured model, thinking on or off, by the
        family of the name the server serves (a catalog id like ``qwen``
        finds the ``qwen3.5`` profile too, CHAT-PERF-9)."""
        family = self.model_name.split(":", 1)[0]
        prof = self.profiles.get(family)
        if prof is None:
            return SamplingProfile(temperature=self.temperature)
        return prof.thinking if thinking else prof.plain

    @staticmethod
    def api_key() -> str | None:
        """The endpoint's key from the environment, or None."""
        value = os.environ.get(API_KEY_ENV, "").strip()
        return value or None


def loaded_placement(snapshot: dict[str, Any], model: str) -> str | None:
    """Where ``model`` runs from a model slot snapshot: ``gpu``,
    ``partial`` or ``cpu``; None when another model or nothing is loaded."""
    if snapshot.get("loaded") != model:
        return None
    placement = snapshot.get("placement")
    return placement if isinstance(placement, str) else None


def slow_mode(config: AssistantConfig, placement: str | None) -> AssistantConfig:
    """The config for a turn while the model runs partly or wholly on the
    processor (CHAT-FAIL-19): a longer idle timeout between chunks and more
    time kept for the last answer, as such a model writes far slower. On the
    GPU, or when unknown, ``config``."""
    if placement not in ("partial", "cpu") or config.slow_mode_idle_factor == 1:
        return config
    factor = config.slow_mode_idle_factor
    return config.model_copy(
        update={
            "idle_timeout_seconds": config.idle_timeout_seconds * factor,
            "answer_reserve_seconds": config.answer_reserve_seconds * factor,
        }
    )


class UnknownModel(ValueError):
    """A chat or research request named a model outside the catalog."""

    def __init__(self, model_id: str, known: list[str]) -> None:
        super().__init__(f"no assistant model {model_id!r}; choose one of {known}")
        self.model_id = model_id
        self.known = known
