"""Performance and local model rows of the agentic chat (CHAT-PERF-4,
CHAT-PERF-5, CHAT-PERF-6, CHAT-PERF-7, CHAT-PERF-9). Fake models only."""

from __future__ import annotations

import tomllib
from pathlib import Path

import anyio

from stonks.app.assistant_chat import _capable
from stonks.assistant.model import ModelTurn
from stonks.assistant.ollama import OllamaChatModel, version_tuple
from stonks.assistant.settings import AssistantConfig
from tests.fakes.ollama_server import FakeOllama, chunk, done

from .chat_support import StreamModel, harness, run

ROOT = Path(__file__).resolve().parents[3]


# ---- CHAT-PERF-4: capabilities, with a config override -----------------------------------


def test_a_capability_set_in_config_wins_over_what_the_server_reports():
    reported = frozenset({"tools", "vision"})
    assert _capable("auto", "vision", reported) is True
    assert _capable("auto", "thinking", reported) is False
    assert _capable(False, "vision", reported) is False  # turned off by the admin
    assert _capable(True, "thinking", reported) is True  # forced on for a known model


# ---- CHAT-PERF-5: answer room and reasoning budget ---------------------------------------


def test_the_reply_reserve_adds_the_reasoning_budget_only_when_thinking():
    cfg = AssistantConfig()
    assert (cfg.max_tokens, cfg.reasoning_budget) == (4096, 4096)
    assert cfg.reserve_tokens(False) == 4096
    assert cfg.reserve_tokens(True) == 8192


# ---- CHAT-PERF-6: a cold load is not part of the turn deadline ---------------------------


def test_a_cold_load_longer_than_the_turn_deadline_still_answers(tmp_path):
    """The deadline runs from the first token: a slow first byte (the model
    loading) is bounded by the first-byte timeout, not the turn deadline."""
    text = "Loaded and answering."
    model = StreamModel(calls=[[("sleep", 0.6), text, ModelTurn(text=text, finish_reason="stop")]])
    h = harness(tmp_path, model, turn_deadline_seconds=0.3, first_byte_timeout_seconds=5)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            with anyio.fail_after(5):
                await h.runtime.wait(tid)
            return tid

    tid = run(go)
    assert h.store.turn(tid).status == "done"
    last = next(w for w in reversed(h.wire(cid)) if w["type"] in ("RUN_FINISHED", "RUN_ERROR"))
    assert last["type"] == "RUN_FINISHED" and last["result"]["ending"] == "answered"


def test_keep_alive_is_an_assistant_setting_sent_on_every_call():
    fake = FakeOllama(chats=[[chunk("hi"), done()]])
    cfg = AssistantConfig(base_url="http://h:11434", keep_alive="45m")
    model = OllamaChatModel(
        cfg.base_url or "",
        "qwen3.5:9b-q4_K_M",
        keep_alive=cfg.keep_alive,
        transport=fake.transport(),
    )

    async def go():
        return [c async for c in model.stream([], [], max_tokens=16, temperature=0.2)]

    run(go)
    assert fake.requests[-1][1]["keep_alive"] == "45m"


# ---- CHAT-PERF-7: the minimum Ollama version ---------------------------------------------


def test_the_minimum_version_has_the_qwen35_and_gemma4_tool_call_fixes():
    """0.17.6 fixed Qwen3.5 tool-call parsing and 0.32.1 Gemma 4 tool calls
    and their continuations: the minimum is at least both."""
    minimum = version_tuple(AssistantConfig().min_ollama_version)
    assert minimum >= version_tuple("0.32.1") > version_tuple("0.17.6")
    shipped = tomllib.loads((ROOT / "config" / "default.toml").read_text(encoding="utf-8"))
    assert shipped["assistant"]["min_ollama_version"] == AssistantConfig().min_ollama_version


# ---- CHAT-PERF-9: sampling per model, thinking and plain ---------------------------------


def test_sampling_comes_from_the_models_profile_with_a_thinking_variant():
    cfg = AssistantConfig(model="qwen")
    thinking, plain = cfg.profile(True), cfg.profile(False)
    assert (thinking.temperature, thinking.top_p, thinking.top_k) == (0.6, 0.95, 20)
    assert (plain.temperature, plain.top_p, plain.top_k) == (0.7, 0.8, 20)
    # the catalog id and the served name find the same profile
    assert AssistantConfig(model="qwen3.5:9b-q4_K_M").profile(True) == thinking
    # a model with no profile uses the one global temperature
    other = AssistantConfig(model="llama3:8b", temperature=0.3)
    assert other.profile(True).temperature == other.profile(False).temperature == 0.3


def test_a_turn_sends_the_profiles_temperature(tmp_path):
    seen: list[float] = []

    class Recording(StreamModel):
        async def stream(self, messages, tools, *, max_tokens, temperature, think=False):
            seen.append(temperature)
            async for c in super().stream(
                messages, tools, max_tokens=max_tokens, temperature=temperature, think=think
            ):
                yield c

    model = Recording(calls=[["ok", ModelTurn(text="ok", finish_reason="stop")]])
    h = harness(tmp_path, model)
    h.cfg.model = "qwen"  # the catalog id, set after: ``model`` is the harness's own argument
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            with anyio.fail_after(5):
                await h.runtime.wait(tid)

    run(go)
    assert seen == [0.7]
