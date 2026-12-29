"""Recorded streams of both candidate models, replayed (CHAT-OBS-10).

qwen3.5:9b and gemma4:12b, over native Ollama (NDJSON) and the
OpenAI-style route (SSE): reasoning deltas, the usage figures, parallel
tool calls, tool calls leaked as text, invalid JSON arguments and an
answer cut at its token limit. The streams under
``tests/fixtures/assistant/ollama/replay`` and ``.../openai`` follow the
shapes the servers send. No network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from stonks.assistant.model import (
    ChatMessage,
    ModelTurn,
    OpenAICompatibleModel,
    ReasoningDelta,
    ThinkingDelta,
    ToolSpec,
)
from stonks.assistant.ollama import OllamaChatModel
from tests.fakes.ollama_server import FakeOllama, chunk, done, fixture

from .chat_support import harness, run

MODELS = {"qwen": "qwen3.5:9b-q4_K_M", "gemma": "gemma4:12b-it-q4_K_M"}
SSE = Path(__file__).resolve().parents[2] / "fixtures" / "assistant" / "openai"
TOOLS = [
    ToolSpec("get_portfolio", "book", {"type": "object", "properties": {}}),
    ToolSpec("get_bars", "prices", {"type": "object", "properties": {}}),
]

both = pytest.mark.parametrize("key", sorted(MODELS))


def _fake(key: str, *chats: list[Any]) -> FakeOllama:
    fake = FakeOllama(chats=list(chats))
    fake.models[MODELS[key]] = {
        "capabilities": ["completion", "tools", "thinking"],
        "digest": f"sha256:{key}",
    }
    return fake


def _native(key: str, fake: FakeOllama) -> OllamaChatModel:
    return OllamaChatModel("http://ollama.lan:11434", MODELS[key], transport=fake.transport())


def _openai(key: str, name: str) -> OpenAICompatibleModel:
    body = (SSE / f"{key}_{name}.sse").read_bytes()

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    return OpenAICompatibleModel(
        "http://ollama.lan:11434/v1", MODELS[key], transport=httpx2.MockTransport(handler)
    )


def _collect(model: Any, think: bool = False) -> list[Any]:
    async def go():
        return [
            c
            async for c in model.stream(
                [ChatMessage("user", "hi")], TOOLS, max_tokens=64, temperature=0.2, think=think
            )
        ]

    return run(go)


def _replay(key: str, name: str) -> list[Any]:
    return fixture(f"replay/{key}_{name}")


# ---- native Ollama ----------------------------------------------------------------------


@both
def test_native_reasoning_deltas_stay_apart_from_the_answer(key):
    out = _collect(_native(key, _fake(key, _replay(key, "reasoning"))), think=True)
    reasoning = "".join(c.text for c in out if isinstance(c, ReasoningDelta))
    assert reasoning == "The person asks about cash. I know it from the last tool."
    assert "".join(c for c in out if isinstance(c, str)) == "You have 1,000 EUR."
    assert out[-1].reasoning == reasoning


@both
def test_native_usage_figures_reach_the_turn(key):
    turn = _collect(_native(key, _fake(key, _replay(key, "usage"))))[-1]
    assert isinstance(turn, ModelTurn)
    assert (turn.prompt_tokens, turn.completion_tokens) == (812, 9)
    assert (turn.load_ms, turn.eval_ms) == (1200, 1500)


@both
def test_native_parallel_tool_calls_keep_both(key):
    turn = _collect(_native(key, _fake(key, _replay(key, "parallel_tools"))))[-1]
    assert [c.name for c in turn.tool_calls] == ["get_portfolio", "get_bars"]
    assert turn.tool_calls[1].arguments == {"ticker": "AAPL.US"}
    assert len({c.id for c in turn.tool_calls}) == 2
    assert turn.finish_reason == "tool_calls"


@both
def test_native_length_is_reported(key):
    turn = _collect(_native(key, _fake(key, _replay(key, "length"))))[-1]
    assert turn.finish_reason == "length" and turn.text == "A long answer that runs out"


def _through_the_loop(tmp_path, key: str, first: list[Any]):
    fake = _fake(key, first, [chunk("Prices read."), done()])
    h = harness(tmp_path, _native(key, fake))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "how is AAPL.US doing?")
            await h.runtime.wait(tid)
            return tid

    tid = run(go)
    return h, cid, tid


@both
def test_native_tool_call_leaked_as_text_still_runs(tmp_path, key):
    h, cid, _ = _through_the_loop(tmp_path, key, _replay(key, "tool_text"))
    assert h.bridge.calls == [("get_bars", {"ticker": "AAPL.US"})]
    wire = h.wire(cid)
    assert "<tool_call>" not in json.dumps(wire)


@both
def test_native_invalid_json_arguments_are_refused_with_valid_history(tmp_path, key):
    h, cid, tid = _through_the_loop(tmp_path, key, _replay(key, "bad_arguments"))
    assert h.bridge.calls == []  # never run with half an argument
    results = [w for w in h.wire(cid) if w["type"] == "TOOL_CALL_RESULT"]
    assert results and "JSON" in json.dumps(results[0])
    assert h.store.turn(tid).status == "done"


@both
def test_native_parallel_calls_each_get_an_answer(tmp_path, key):
    h, cid, _ = _through_the_loop(tmp_path, key, _replay(key, "parallel_tools"))
    assert [n for n, _ in h.bridge.calls] == ["get_portfolio", "get_bars"]
    starts = {w["toolCallId"] for w in h.wire(cid) if w["type"] == "TOOL_CALL_START"}
    ends = {w["toolCallId"] for w in h.wire(cid) if w["type"] == "TOOL_CALL_RESULT"}
    assert len(starts) == 2 and starts == ends


# ---- the OpenAI-style route -------------------------------------------------------------


@both
def test_sse_reasoning_and_the_usage_chunk(key):
    out = _collect(_openai(key, "reasoning_usage"))
    assert "".join(c.text for c in out if isinstance(c, ThinkingDelta)) == "Cash question."
    turn = out[-1]
    assert turn.text == "You have 1,000 EUR." and turn.finish_reason == "stop"
    assert (turn.prompt_tokens, turn.completion_tokens) == (812, 9)


@both
def test_sse_parallel_tool_calls_are_assembled(key):
    turn = _collect(_openai(key, "parallel_tools"))[-1]
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [
        ("call_a", "get_portfolio", {}),
        ("call_b", "get_bars", {"ticker": "AAPL.US"}),
    ]


@both
def test_sse_invalid_json_arguments_are_kept_raw(key):
    turn = _collect(_openai(key, "bad_arguments"))[-1]
    assert turn.tool_calls[0].arguments == {"_raw": '{"ticker": "AAPL'}


@both
def test_sse_length_is_reported(key):
    turn = _collect(_openai(key, "length"))[-1]
    assert turn.finish_reason == "length" and turn.completion_tokens == 9
