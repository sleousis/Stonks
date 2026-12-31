"""A fake Ollama server on an ``httpx2.MockTransport``: no test ever calls a
real model. ``/api/chat`` plays scripted NDJSON streams (with optional
pauses), ``/api/version``, ``/api/show``, ``/api/ps`` and ``/api/generate``
answer from fields you set. Streams under ``tests/fixtures/assistant/ollama``
follow the shapes Ollama 0.12 sends (synthetic, written from its API docs)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
import httpx2

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "assistant" / "ollama"


class _Body(httpx2.AsyncByteStream):
    def __init__(self, steps: list[Any]) -> None:
        self._steps = steps

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for step in self._steps:
            if isinstance(step, (int, float)):
                await anyio.sleep(step)
            elif isinstance(step, bytes):
                yield step
            else:
                yield (json.dumps(step) + "\n").encode()

    async def aclose(self) -> None:
        return None


def chunk(
    content: str = "", *, thinking: str = "", calls: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if thinking:
        message["thinking"] = thinking
    if calls:
        message["tool_calls"] = calls
    return {"model": "qwen3.5:9b-q4_K_M", "message": message, "done": False}


def done(reason: str = "stop", *, prompt: int = 120, completion: int = 40) -> dict[str, Any]:
    return {
        "model": "qwen3.5:9b-q4_K_M",
        "message": {"role": "assistant", "content": ""},
        "done": True,
        "done_reason": reason,
        "prompt_eval_count": prompt,
        "eval_count": completion,
        "eval_duration": 800_000_000,
        "load_duration": 50_000_000,
    }


def fixture(name: str) -> list[Any]:
    """A stored stream: one JSON object per line."""
    lines = (FIXTURES / f"{name}.ndjson").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


@dataclass
class FakeOllama:
    version: str = "0.40.21"
    models: dict[str, dict[str, Any]] = field(
        default_factory=lambda: {
            "qwen3.5:9b-q4_K_M": {
                "capabilities": ["completion", "tools", "thinking"],
                "digest": "sha256:abc123",
                "model_info": {"qwen35.context_length": 262144},
            }
        }
    )
    loaded: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])
    #: One scripted stream per /api/chat call: dicts (lines), numbers (pauses), bytes.
    chats: list[list[Any]] = field(default_factory=list[list[Any]])
    #: Answer /api/chat with this status and body instead.
    chat_error: tuple[int, str] | None = None
    down: bool = False
    #: The window of a load that names none: 4k on a card under 24 GB (Ollama's docs).
    default_context: int = 4096
    #: How many times a model was loaded or loaded again with another window.
    loads: int = 0
    #: The digest ``/api/tags`` lists for a model (the real server sends none
    #: in ``/api/show``).
    tag_digests: dict[str, str] = field(default_factory=dict[str, str])
    #: The full name ``/api/tags`` lists a model under, when it differs.
    listed_as: dict[str, str] = field(default_factory=dict[str, str])
    requests: list[tuple[str, dict[str, Any]]] = field(
        default_factory=list[tuple[str, dict[str, Any]]]
    )

    def _load(self, name: str, body: dict[str, Any]) -> None:
        """Every request that runs the model loads it with the window it asks
        for, at most the model's own, and loads it again when that differs."""
        if body.get("keep_alive") == 0:
            self.loaded.pop(name, None)
            return
        info: dict[str, Any] = self.models[name].get("model_info") or {}
        most = max((v for k, v in info.items() if k.endswith(".context_length")), default=1 << 30)
        window = min((body.get("options") or {}).get("num_ctx") or self.default_context, most)
        if self.loaded.get(name, {}).get("context_length") != window:
            self.loads += 1
            self.loaded[name] = {
                "size": 6_000_000_000,
                "size_vram": 6_000_000_000,
                "context_length": window,
            }

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if self.down:
            raise httpx2.ConnectError("Connection refused", request=request)
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        self.requests.append((path, body))
        if path == "/api/version":
            return httpx2.Response(200, json={"version": self.version})
        if path == "/api/show":
            model = self.models.get(body.get("model", ""))
            if model is None:
                return httpx2.Response(
                    404, json={"error": f"model '{body.get('model')}' not found"}
                )
            return httpx2.Response(200, json=model)
        if path == "/api/ps":
            return httpx2.Response(
                200, json={"models": [{"name": k, **v} for k, v in self.loaded.items()]}
            )
        if path == "/api/tags":
            listed = [
                {"name": self.listed_as.get(k, k), "digest": self.tag_digests.get(k)}
                for k in self.models
            ]
            return httpx2.Response(200, json={"models": listed})
        if path == "/api/generate":
            name = body.get("model", "")
            if name not in self.models:
                return httpx2.Response(404, json={"error": "not found"})
            self._load(name, body)
            return httpx2.Response(200, json={"done": True})
        if path == "/api/chat":
            if self.chat_error is not None:
                status, text = self.chat_error
                return httpx2.Response(status, json={"error": text})
            if body.get("model") not in self.models:
                return httpx2.Response(
                    404,
                    json={"error": f"model '{body.get('model')}' not found, try pulling it first"},
                )
            self._load(body["model"], body)
            steps = self.chats.pop(0) if self.chats else [chunk("ok"), done()]
            return httpx2.Response(
                200, stream=_Body(steps), headers={"content-type": "application/x-ndjson"}
            )
        return httpx2.Response(404, json={"error": "no route"})

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)
