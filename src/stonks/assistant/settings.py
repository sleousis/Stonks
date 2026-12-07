"""``[assistant]`` settings: the in-app AI assistant (roadmap 20.4).

The assistant is off until ``base_url`` names an OpenAI-compatible chat
completions endpoint (Ollama, vLLM, a llama.cpp server). The API key is
optional and read from ``STONKS_ASSISTANT_API_KEY`` only, never from TOML.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.assistant.briefings import BriefingSettings
from stonks.assistant.grounding import GroundingSettings

API_KEY_ENV = "STONKS_ASSISTANT_API_KEY"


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
    }
)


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
        default_factory=lambda: ["oos", "deflated_sharpe", "pbo"], min_length=1
    )
    #: Shortest hypothesis and premortem a proposal may state (P1).
    min_hypothesis_chars: int = Field(default=40, ge=1, le=2_000)
    min_premortem_chars: int = Field(default=20, ge=1, le=2_000)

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
    #: The model name the endpoint serves.
    model: str = "qwen3.5:9b-q4_K_M"
    #: Model calls per turn (each tool round is one step).
    max_steps: int = Field(default=8, ge=1, le=50)
    #: Tokens the model may write per call (the answer).
    max_tokens: int = Field(default=4096, ge=16, le=32768)
    #: Extra tokens for reasoning when Thinking is on.
    reasoning_budget: int = Field(default=4096, ge=0, le=32768)
    #: Context window sent on every native call (CHAT-MEM-1: 32k floor).
    num_ctx: int = Field(default=32768, ge=2048, le=1_048_576)
    keep_alive: str = Field(default="30m", max_length=16)
    #: Deprecated alias of ``turn_deadline_seconds``.
    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    #: The three timeouts of every model call (CHAT-FAIL-15).
    connect_timeout_seconds: float = Field(default=3.0, gt=0, le=60)
    first_byte_timeout_seconds: float = Field(default=90.0, gt=0, le=900)
    idle_timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    #: One turn ends within this, from its first token (CHAT-FAIL-1).
    turn_deadline_seconds: float = Field(default=300.0, gt=0, le=3600)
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
    #: Older Ollama servers parse tool calls of new models badly.
    min_ollama_version: str = "0.12.6"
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

    @model_validator(mode="after")
    def _chat_floor(self) -> AssistantConfig:
        # CHAT-GRND-3: flag is the floor for chat turns.
        if self.grounding.mode == "off":
            raise ValueError("[assistant.grounding] mode 'off' is not allowed: use flag or rewrite")
        return self

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.base_url.strip())

    @property
    def deadline_seconds(self) -> float:
        """The turn deadline (``timeout_seconds`` is its deprecated alias)."""
        return self.timeout_seconds or self.turn_deadline_seconds

    def profile(self, thinking: bool) -> SamplingProfile:
        """Sampling for the configured model, thinking on or off."""
        family = self.model.split(":", 1)[0]
        prof = self.profiles.get(family)
        if prof is None:
            return SamplingProfile(temperature=self.temperature)
        return prof.thinking if thinking else prof.plain

    @staticmethod
    def api_key() -> str | None:
        """The endpoint's key from the environment, or None."""
        value = os.environ.get(API_KEY_ENV, "").strip()
        return value or None
