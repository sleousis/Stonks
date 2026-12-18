"""The model catalog, the thinking switch and their settings (docs/assistant.md).

Owner decision 2026-12-06: both local models ship, Gemma 4 12B is the
default, thinking is off by default, and a person can switch model and
thinking per message."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import anyio
import httpx2
import pytest
from pydantic import ValidationError

from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.loop import AgentLoop
from stonks.assistant.model import (
    EFFORT_OFF,
    EFFORT_ON,
    ChatMessage,
    ModelTurn,
    OpenAICompatibleModel,
    ThinkingDelta,
)
from stonks.assistant.settings import AssistantConfig, AssistantModelSpec, UnknownModel
from stonks.assistant.store import ConversationStore
from stonks.assistant.tools import ToolBridge, ToolInfo, ToolOutcome
from stonks.config import load_settings
from stonks.config_overrides import apply_override
from stonks.config_overrides.catalog import find_setting
from stonks.store.state import SqliteState

# ---- the catalog -------------------------------------------------------------------


def test_default_catalog_is_gemma_then_qwen_then_qwen4_with_thinking_off():
    cfg = AssistantConfig()
    assert [m.id for m in cfg.models] == ["gemma", "qwen", "qwen4"]
    # the owner's decision of 2026-12-06: Gemma by default, thinking off
    assert cfg.model == "gemma" and cfg.thinking_default == "off"
    gemma, qwen, qwen4 = cfg.models
    # the mixture of experts model served by Strata (2026-12-18)
    assert qwen4.model == "qwen4-35b-a3b-compact" and qwen4.cutoff is None
    assert qwen4.supports_thinking and not qwen4.supports_vision
    assert gemma.model == "gemma4:12b-it-q4_K_M" and gemma.label == "Gemma 4 12B"
    assert gemma.cutoff == date(2025, 1, 31)
    assert qwen.model == "qwen3.5:9b-q4_K_M" and qwen.cutoff is None
    assert gemma.supports_thinking and qwen.supports_thinking
    assert cfg.default_spec.id == "gemma" and cfg.model_name == "gemma4:12b-it-q4_K_M"
    assert cfg.thinking_on is False


def test_the_shipped_toml_matches_the_owner_decision():
    cfg = load_settings().assistant
    assert cfg.default_spec.id == "gemma" and cfg.thinking_default == "off"
    assert {m.id: m.model for m in cfg.models} == {
        "gemma": "gemma4:12b-it-q4_K_M",
        "qwen": "qwen3.5:9b-q4_K_M",
        "qwen4": "qwen4-35b-a3b-compact",
    }
    assert cfg.cutoff_for("gemma") == date(2025, 1, 31)
    assert cfg.cutoff_for("qwen") is None


def test_model_ids_are_unique():
    spec = AssistantModelSpec(id="a", label="A", model="a:1")
    with pytest.raises(ValidationError, match="unique"):
        AssistantConfig(models=[spec, spec])


def test_the_default_model_is_an_id_or_a_served_name():
    assert AssistantConfig(model="gemma").default_spec.id == "gemma"
    assert AssistantConfig(model="gemma4:12b-it-q4_K_M").default_spec.id == "gemma"


def test_a_name_outside_the_catalog_is_sent_as_it_is():
    cfg = AssistantConfig(model="llama3.1")
    assert cfg.model_name == "llama3.1"
    assert cfg.default_spec.supports_thinking is False
    assert cfg.model_copy(update={"thinking_default": "on"}).thinking_on is False
    assert cfg.cutoff_for() is None


def test_thinking_needs_the_capability_and_the_admin():
    on = AssistantConfig(thinking_default="on")
    assert on.thinking_on is True
    assert on.model_copy(update={"thinking": False}).thinking_on is False  # CHAT-THINK-9
    assert on.model_copy(update={"thinking_allowed": False}).thinking_on is False


def test_for_turn_switches_model_thinking_and_cutoff():
    cfg = AssistantConfig(model="gemma")
    qwen = cfg.for_turn("qwen", True)
    assert qwen.model == "qwen3.5:9b-q4_K_M"  # the served name, for every client
    assert qwen.thinking_on is True
    assert qwen.research.model_cutoff is None  # no research with Qwen
    gemma = cfg.for_turn(None, None)
    assert gemma.model_name == "gemma4:12b-it-q4_K_M" and gemma.thinking_on is False
    assert gemma.research.model_cutoff == date(2025, 1, 31)
    # idempotent
    assert gemma.for_turn(None).research.model_cutoff == date(2025, 1, 31)
    with pytest.raises(UnknownModel, match="choose one of"):
        cfg.for_turn("gpt")


def test_research_cutoff_setting_belongs_to_the_default_model_only():
    cfg = AssistantConfig(model="gemma")
    cfg = cfg.model_copy(
        update={"research": cfg.research.model_copy(update={"model_cutoff": date(2025, 6, 30)})}
    )
    assert cfg.for_turn().research.model_cutoff == date(2025, 6, 30)
    assert cfg.for_turn("qwen").research.model_cutoff is None
    # with qwen as the default, the setting gives qwen a cutoff
    as_qwen = cfg.model_copy(update={"model": "qwen"})
    assert as_qwen.for_turn().research.model_cutoff == date(2025, 6, 30)
    assert as_qwen.for_turn("gemma").research.model_cutoff == date(2025, 1, 31)


def test_thinking_raises_the_token_limit():
    cfg = AssistantConfig()
    assert cfg.call_max_tokens == 4096
    assert cfg.for_turn(thinking=True).call_max_tokens == 4096 + 4096  # answer + reasoning budget


def test_blank_values_mean_unset():
    cfg = AssistantConfig(base_url="  ")
    assert cfg.base_url is None and not cfg.enabled
    assert (
        AssistantConfig.model_validate({"research": {"model_cutoff": ""}}).research.model_cutoff
        is None
    )


# ---- env overrides ---------------------------------------------------------------------


def test_env_overrides_the_assistant(monkeypatch):
    monkeypatch.setenv("STONKS_ASSISTANT_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("STONKS_ASSISTANT_MODEL", "gemma")
    monkeypatch.setenv("STONKS_ASSISTANT_MAX_TOKENS", "2048")
    monkeypatch.setenv("STONKS_ASSISTANT_THINKING", "on")
    monkeypatch.setenv("STONKS_ASSISTANT_MODEL_CUTOFF", "2025-03-31")
    cfg = load_settings().assistant
    assert cfg.base_url == "http://127.0.0.1:11434/v1" and cfg.enabled
    assert cfg.model == "gemma" and cfg.model_name == "gemma4:12b-it-q4_K_M"
    assert cfg.max_tokens == 2048
    assert cfg.thinking_default == "on" and cfg.thinking_on
    assert cfg.research.model_cutoff == date(2025, 3, 31)
    # the TOML's catalog and research budgets stay
    assert [m.id for m in cfg.models] == ["gemma", "qwen", "qwen4"]
    assert cfg.research.max_trials == 200


def test_the_compose_name_of_the_endpoint_still_works(monkeypatch):
    monkeypatch.delenv("STONKS_ASSISTANT_BASE_URL", raising=False)
    monkeypatch.setenv("STONKS_AI_BASE_URL", "http://model-server:11434/v1")
    assert load_settings().assistant.base_url == "http://model-server:11434/v1"
    monkeypatch.setenv("STONKS_ASSISTANT_BASE_URL", "http://127.0.0.1:11434/v1")
    assert load_settings().assistant.base_url == "http://127.0.0.1:11434/v1"


def test_blank_env_changes_nothing(monkeypatch):
    monkeypatch.setenv("STONKS_ASSISTANT_MODEL", " ")
    assert load_settings().assistant.model == "gemma"


def test_bad_env_value_fails_loudly(monkeypatch):
    monkeypatch.setenv("STONKS_ASSISTANT_THINKING", "maybe")
    with pytest.raises(ValidationError):
        load_settings()


# ---- console overrides ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "value", "check"),
    [
        ("assistant.thinking_default", "on", lambda a: a.thinking_on),
        ("assistant.max_tokens", 2048, lambda a: a.max_tokens == 2048),
        ("assistant.thinking_allowed", False, lambda a: not a.thinking_allowed),
        ("assistant.lock_to_default", True, lambda a: a.lock_to_default),
        (
            "assistant.research.model_cutoff",
            "2025-01-31",
            lambda a: a.research.model_cutoff == date(2025, 1, 31),
        ),
        ("assistant.research.model_cutoff", "", lambda a: a.research.model_cutoff is None),
        ("assistant.model", "qwen", lambda a: a.default_spec.id == "qwen"),
        (
            "assistant.base_url",
            "http://127.0.0.1:11434/v1",
            lambda a: a.base_url == "http://127.0.0.1:11434/v1",
        ),
    ],
)
def test_console_may_edit_the_assistant(key, value, check):
    settings = load_settings()
    entry = find_setting(settings, key)
    assert entry is not None and entry.group == "assistant" and entry.applies == "next_run"
    assert check(apply_override(settings, key, value).assistant)


def test_console_refuses_a_bad_thinking_value_and_the_gated_settings():
    settings = load_settings()
    with pytest.raises(ValueError):
        apply_override(settings, "assistant.thinking_default", "sometimes")
    # the model list stays in the TOML; a remote base_url set from the
    # console still needs an admin's acceptance before any chat runs
    assert find_setting(settings, "assistant.models") is None


# ---- the OpenAI-compatible client ----------------------------------------------------


def _sse(chunks: list[dict[str, Any]]) -> bytes:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]
    return "".join(lines).encode()


def _run(model: OpenAICompatibleModel) -> list[Any]:
    async def go() -> list[Any]:
        return [
            c
            async for c in model.stream(
                [ChatMessage(role="user", content="hi")], [], max_tokens=64, temperature=0.1
            )
        ]

    return anyio.run(go)


def _thinking_model(
    seen: dict[str, Any], *, thinking: bool, supports: bool, key: str = "reasoning"
):
    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        body = _sse(
            [
                {"choices": [{"delta": {key: "Let me think."}}]},
                {"choices": [{"delta": {key: " Done."}}]},
                {"choices": [{"delta": {"content": "Hello"}, "finish_reason": "stop"}]},
            ]
        )
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    return OpenAICompatibleModel(
        "http://llm.local/v1",
        "qwen3.5:9b-q4_K_M",
        transport=httpx2.MockTransport(handler),
        thinking=thinking,
        supports_thinking=supports,
    )


def test_thinking_off_sends_reasoning_effort_none():
    seen: dict[str, Any] = {}
    _run(_thinking_model(seen, thinking=False, supports=True))
    assert seen["body"]["reasoning_effort"] == EFFORT_OFF == "none"


def test_thinking_on_sends_an_effort():
    seen: dict[str, Any] = {}
    _run(_thinking_model(seen, thinking=True, supports=True))
    assert seen["body"]["reasoning_effort"] == EFFORT_ON


def test_a_model_without_thinking_sends_no_switch():
    seen: dict[str, Any] = {}
    _run(_thinking_model(seen, thinking=True, supports=False))
    assert "reasoning_effort" not in seen["body"]


@pytest.mark.parametrize("key", ["reasoning", "reasoning_content"])
def test_thinking_streams_apart_and_never_counts_as_the_answer(key):
    chunks = _run(_thinking_model({}, thinking=True, supports=True, key=key))
    assert chunks[:2] == [ThinkingDelta("Let me think."), ThinkingDelta(" Done.")]
    assert chunks[2] == "Hello"
    turn = chunks[-1]
    assert isinstance(turn, ModelTurn)
    assert turn.text == "Hello"
    assert turn.reasoning == "Let me think. Done."


# ---- the loop ---------------------------------------------------------------------------


class _NoTools(ToolBridge):
    async def tools(self) -> list[ToolInfo]:
        return []

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        raise AssertionError("no tool runs here")  # pragma: no cover


def test_loop_streams_thinking_as_its_own_event_and_stores_only_the_answer(tmp_path):
    path = tmp_path / "s.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    store = ConversationStore(lambda: SqliteState(path))
    conv = store.create("usr_owner", "t")
    model = FakeChatModel(
        turns=[Script(text="The answer.", thinking="Hmm.")], thinking=True, supports_thinking=True
    )
    cfg = AssistantConfig(base_url="http://x/v1").for_turn(thinking=True)
    loop = AgentLoop(model, _NoTools(), store, cfg, owner_id="usr_owner")

    async def go():
        return [e async for e in loop.send(conv.id, "hi")]

    events = anyio.run(go)
    kinds = [e.kind for e in events]
    assert kinds.index("thinking") < kinds.index("text")
    assert next(e for e in events if e.kind == "thinking").data == {"delta": "Hmm.", "step": 1}
    answer = "".join(e.data["delta"] for e in events if e.kind == "text")
    assert "Hmm." not in answer
    stored = [m for m in store.messages(conv.id) if m.role == "assistant"]
    assert [m.content for m in stored] == ["The answer."]
    # thinking on asks for the larger token limit
    assert model.requests[0][2] == 4096 + 4096
