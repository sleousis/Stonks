"""Native Ollama behind the ChatModel seam, the probes and the error codes
(design 6.2, 6.6; CHAT-FAIL-15, CHAT-FAIL-16, CHAT-PERF-1). Fake server only."""

from __future__ import annotations

import json

import pytest

from stonks.assistant.errors import ModelTimeout, classify
from stonks.assistant.model import (
    ChatMessage,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolSpec,
)
from stonks.assistant.ollama import OllamaChatModel, OllamaProbe, root_url, version_tuple
from tests.fakes.ollama_server import FakeOllama, chunk, done, fixture

from .chat_support import run

MODEL = "qwen3.5:9b-q4_K_M"


def _model(fake: FakeOllama, **kw) -> OllamaChatModel:
    return OllamaChatModel("http://ollama.lan:11434/v1", MODEL, transport=fake.transport(), **kw)


def _collect(model: OllamaChatModel, messages=None, tools=(), think=False):
    async def go():
        return [
            c
            async for c in model.stream(
                messages or [ChatMessage("user", "hi")],
                list(tools),
                max_tokens=64,
                temperature=0.2,
                think=think,
            )
        ]

    return run(go)


def test_root_url_drops_v1():
    assert root_url("http://h:11434/v1/") == "http://h:11434"
    assert root_url("http://h:11434") == "http://h:11434"


def test_plain_stream_and_metrics():
    fake = FakeOllama(chats=[fixture("plain")])
    out = _collect(_model(fake, num_ctx=32768, keep_alive="30m"))
    assert "".join(c for c in out if isinstance(c, str)) == "Your cash is 1,000 EUR."
    turn = out[-1]
    assert isinstance(turn, ModelTurn)
    assert (turn.prompt_tokens, turn.completion_tokens, turn.load_ms, turn.eval_ms) == (
        812,
        9,
        40,
        700,
    )
    assert turn.finish_reason == "stop"
    _, body = fake.requests[-1]
    assert body["options"]["num_ctx"] == 32768 and body["keep_alive"] == "30m"
    assert body["stream"] is True and body["think"] is False


def test_thinking_and_native_tool_calls():
    fake = FakeOllama(chats=[fixture("thinking_tool")])
    tools = [ToolSpec("get_portfolio", "book", {"type": "object", "properties": {}})]
    out = _collect(_model(fake), tools=tools, think=True)
    reasoning = "".join(c.text for c in out if isinstance(c, ReasoningDelta))
    assert reasoning == "The person asks about cash. I should read the portfolio."
    turn = out[-1]
    assert turn.tool_calls[0].name == "get_portfolio"
    assert turn.tool_calls[0].arguments == {"portfolio_id": "pf_default"}
    assert turn.finish_reason == "tool_calls" and turn.reasoning == reasoning
    _, body = fake.requests[-1]
    assert body["think"] is True and body["tools"][0]["function"]["name"] == "get_portfolio"


def test_length_is_reported():
    out = _collect(_model(FakeOllama(chats=[fixture("length")])))
    assert out[-1].finish_reason == "length"


def test_history_and_images_are_sent_natively():
    fake = FakeOllama()
    msgs = [
        ChatMessage("user", "look", images=(b"\x89PNG",)),
        ChatMessage("assistant", "", tool_calls=(ToolCall("c1", "get_bars", {"ticker": "A"}),)),
        ChatMessage("tool", '{"ok": true}', tool_call_id="c1", name="get_bars"),
    ]
    _collect(_model(fake), messages=msgs)
    _, body = fake.requests[-1]
    sent = body["messages"]
    assert sent[0]["images"] == ["iVBORw=="]
    assert sent[1]["tool_calls"] == [
        {"function": {"name": "get_bars", "arguments": {"ticker": "A"}}}
    ]
    assert sent[2] == {"role": "tool", "content": '{"ok": true}', "tool_name": "get_bars"}


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (lambda f: setattr(f, "down", True), "model_offline"),
        (lambda f: setattr(f, "chat_error", (503, "server busy")), "model_overloaded"),
        (lambda f: f.models.clear(), "model_not_found"),
        (lambda f: f.chats.append(fixture("oom")), "model_oom"),
        (lambda f: f.chats.append([b"not json\n"]), "internal"),
    ],
)
def test_failures_map_to_plain_codes(setup, code):
    fake = FakeOllama()
    setup(fake)
    with pytest.raises(ModelError) as info:
        _collect(_model(fake))
    assert classify(info.value).code == code


def test_connect_timeout_has_its_own_code():
    err = ModelTimeout("model_connect_timeout", 3)
    assert classify(err).code == "model_connect_timeout"
    assert "did not answer" in classify(err).message


def test_a_stream_without_done_is_an_error():
    with pytest.raises(ModelError):
        _collect(_model(FakeOllama(chats=[[chunk("half")]])))


def test_probe_reads_version_capabilities_and_gpu_share():
    fake = FakeOllama()
    fake.loaded[MODEL] = {"size": 8_000, "size_vram": 6_000, "context_length": 32768}
    probe = OllamaProbe("http://ollama.lan:11434/v1", transport=fake.transport())
    info = run(lambda: probe.info(MODEL))
    assert info.reachable and info.installed and info.loaded
    assert info.version == "0.40.21" and info.gpu_share == 0.75
    assert "tools" in info.capabilities and "vision" not in info.capabilities
    assert info.context_length == 262144 and info.loaded_context == 32768
    assert info.digest == "sha256:abc123"


def test_probe_when_down_is_unreachable_not_raising():
    fake = FakeOllama(down=True)
    probe = OllamaProbe("http://x", transport=fake.transport())
    info = run(lambda: probe.info(MODEL))
    assert not info.reachable and info.error


def test_warm_loads_with_an_empty_generate():
    fake = FakeOllama()
    probe = OllamaProbe("http://x", transport=fake.transport())
    assert run(lambda: probe.warm(MODEL, "30m", num_ctx=32768))
    path, body = fake.requests[-1]
    assert path == "/api/generate" and "prompt" not in body
    assert body == {"model": MODEL, "keep_alive": "30m", "options": {"num_ctx": 32768}}
    assert fake.loaded[MODEL]["context_length"] == 32768


def test_version_compare():
    assert version_tuple("0.12.6") >= version_tuple("0.12.6") > version_tuple("0.11.10")


def test_gemma_style_tool_text_runs_through_the_chat_loop(tmp_path):
    from .chat_support import harness

    fake = FakeOllama(chats=[fixture("gemma_tool_text"), [chunk("Prices read."), done()]])
    fake.models["gemma4:12b"] = {"capabilities": ["completion"]}
    model = OllamaChatModel("http://x", "gemma4:12b", transport=fake.transport())
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "how is AAPL.US doing?")
            await h.runtime.wait(tid)

    run(go)
    assert h.bridge.calls == [("get_bars", {"ticker": "AAPL.US"})]
    text = "".join(w["delta"] for w in h.wire(cid) if w["type"] == "TEXT_MESSAGE_CONTENT")
    assert text == "Prices read." and "<tool_call>" not in json.dumps(h.wire(cid))


def test_the_digest_of_an_idle_model_comes_from_the_list():
    """The real ``/api/show`` sends none and ``/api/ps`` lists loaded models
    only, so a new pull stayed unseen until the model was loaded (CHAT-OBS-9)."""
    fake = FakeOllama(models={MODEL: {"capabilities": []}}, tag_digests={MODEL: "d2"})
    info = run(
        lambda: OllamaProbe("http://ollama.lan:11434", transport=fake.transport()).info(MODEL)
    )
    assert info.installed and not info.loaded
    assert info.digest == "d2"


def test_a_name_without_a_tag_finds_its_latest_digest():
    fake = FakeOllama(models={"own": {"capabilities": []}}, listed_as={"own": "own:latest"})
    fake.tag_digests = {"own": "d3"}
    info = run(
        lambda: OllamaProbe("http://ollama.lan:11434", transport=fake.transport()).info("own")
    )
    assert info.digest == "d3"
