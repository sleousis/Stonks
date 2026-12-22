"""keep_alive reaches Ollama on every assistant request, so an idle model
unloads after 15 minutes (performance plan row 25, owner decision 2026-12-21).
Other OpenAI-compatible servers get a clean body."""

from __future__ import annotations

import json
from typing import Any

import anyio
import httpx2

from stonks.app.assistant import default_model
from stonks.assistant.model import ChatMessage, ChatModel, OpenAICompatibleModel
from stonks.assistant.settings import AssistantConfig


def _sse() -> bytes:
    chunk = {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()


def _body(model: ChatModel) -> dict[str, Any]:
    assert isinstance(model, OpenAICompatibleModel)
    seen: dict[str, Any] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, content=_sse(), headers={"content-type": "text/event-stream"})

    model._transport = httpx2.MockTransport(handler)

    async def run() -> None:
        async for _ in model.stream(
            [ChatMessage(role="user", content="hi")], [], max_tokens=8, temperature=0.1
        ):
            pass

    anyio.run(run)
    return seen["body"]


def test_the_default_keep_alive_is_15_minutes():
    assert AssistantConfig().keep_alive == "15m"


def test_an_openai_model_sends_keep_alive_only_when_given():
    assert "keep_alive" not in _body(OpenAICompatibleModel("http://x/v1", "m"))
    assert _body(OpenAICompatibleModel("http://x/v1", "m", keep_alive="15m"))["keep_alive"] == "15m"


def test_default_model_sends_keep_alive_to_ollama():
    cfg = AssistantConfig(base_url="http://127.0.0.1:11434/v1", provider="ollama")
    assert _body(default_model(cfg))["keep_alive"] == "15m"


def test_default_model_sends_keep_alive_when_auto_has_not_ruled_ollama_out():
    cfg = AssistantConfig(base_url="http://127.0.0.1:11434/v1", keep_alive="5m")
    assert _body(default_model(cfg))["keep_alive"] == "5m"


def test_default_model_sends_no_keep_alive_to_an_openai_server():
    cfg = AssistantConfig(base_url="http://127.0.0.1:8091/v1", provider="openai")
    assert "keep_alive" not in _body(default_model(cfg))
    auto = AssistantConfig(base_url="http://127.0.0.1:8091/v1")
    body = _body(default_model(auto, provider="openai"))
    assert "keep_alive" not in body
