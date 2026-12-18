"""A model server that speaks only the OpenAI API (Strata, vLLM, a
llama.cpp server): ``provider = "auto"`` must pick the OpenAI route for
it, and must not mistake it for Ollama (docs/operations.md#ai-assistant).

Strata answers ``GET /api/version`` with a JSON 404 and serves
``/v1/chat/completions`` on its own port (8091 on the owner's PC)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import anyio
import httpx2
import pytest

from stonks.app import assistant as legacy_mod
from stonks.app.assistant_chat import AssistantChatService, declared_capabilities
from stonks.app.last_known import AsyncSingleFlight
from stonks.assistant.model import OpenAICompatibleModel
from stonks.assistant.settings import AssistantConfig, AssistantModelSpec


def _openai_only(seen: list[str]) -> httpx2.MockTransport:
    """Every Ollama route is a JSON 404, as Strata answers it."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.url.path)
        if request.url.path.startswith("/api/"):
            return httpx2.Response(404, json={"error": {"message": "not found"}})
        return httpx2.Response(200, json={"object": "list", "data": []})

    return httpx2.MockTransport(handler)


def _service(monkeypatch: pytest.MonkeyPatch, cfg: AssistantConfig, transport: Any) -> Any:
    svc = AssistantChatService.__new__(AssistantChatService)
    svc._legacy = SimpleNamespace(model_factory=legacy_mod.default_model)
    svc.transport = transport
    svc._provider_cache = None
    svc._probes = AsyncSingleFlight()
    monkeypatch.setattr(AssistantChatService, "config", property(lambda _s: cfg))
    return svc


def test_auto_picks_the_openai_route_for_a_strata_server(monkeypatch: pytest.MonkeyPatch):
    seen: list[str] = []
    cfg = AssistantConfig(base_url="http://127.0.0.1:8091/v1", model="qwen4-35b-a3b-compact")
    svc = _service(monkeypatch, cfg, _openai_only(seen))

    assert anyio.run(svc._provider) == "openai"
    assert seen == ["/api/version"]


def test_the_chat_model_for_a_strata_server_keeps_its_v1_url(monkeypatch: pytest.MonkeyPatch):
    cfg = AssistantConfig(base_url="http://127.0.0.1:8091/v1", model="qwen4-35b-a3b-compact")
    svc = _service(monkeypatch, cfg, _openai_only([]))

    model = anyio.run(svc._model, False)

    assert isinstance(model, OpenAICompatibleModel)
    assert model.name == "qwen4-35b-a3b-compact"
    assert model.base_url.rstrip("/") == "http://127.0.0.1:8091/v1"


def test_an_ollama_server_is_still_found_natively(monkeypatch: pytest.MonkeyPatch):
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=json.dumps({"version": "0.40.21"}))

    cfg = AssistantConfig(base_url="http://127.0.0.1:11434/v1", model="gemma")
    svc = _service(monkeypatch, cfg, httpx2.MockTransport(handler))

    assert anyio.run(svc._provider) == "ollama"


# ---- what the chat may offer on a server that is not probed ---------------------------


def _strata_cfg(**kw: Any) -> AssistantConfig:
    models = [
        AssistantModelSpec(
            id="qwen4",
            label="Qwen4 35B-A3B",
            model="qwen4-35b-a3b-compact",
            supports_thinking=True,
            supports_vision=False,
        )
    ]
    return AssistantConfig(base_url="http://127.0.0.1:8091/v1", models=models, model="qwen4", **kw)


def test_an_openai_endpoint_offers_what_the_catalog_says_the_model_can_do():
    """Before, the status said no thinking for every OpenAI endpoint, so the
    console hid the switch although the turn would think."""
    caps = declared_capabilities(_strata_cfg())
    assert (caps.tools, caps.vision, caps.thinking) == (True, False, True)


def test_a_forced_setting_beats_the_catalog():
    caps = declared_capabilities(_strata_cfg(thinking=False, vision=True, tools=False))
    assert (caps.tools, caps.vision, caps.thinking) == (False, True, False)


def test_a_model_outside_the_catalog_offers_no_thinking_or_pictures():
    cfg = AssistantConfig(base_url="http://127.0.0.1:8091/v1", model="some-served-name")
    caps = declared_capabilities(cfg)
    assert (caps.tools, caps.vision, caps.thinking) == (True, False, False)
