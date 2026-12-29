"""Native Ollama: streamed chat, capabilities and load state (design 6.2, 6.6).

:class:`OllamaChatModel` speaks ``POST /api/chat`` (NDJSON stream) behind
the :class:`~stonks.assistant.model.ChatModel` seam, so ``think``,
``num_ctx``, ``keep_alive`` and images go through, and reasoning arrives
as its own field. :class:`OllamaProbe` reads ``/api/version``,
``/api/show`` and ``/api/ps`` for the status line, and warms the model
with an empty ``/api/generate`` that runs to the end in
:mod:`stonks.assistant.model_load` (Ollama aborts a load whose client
leaves).

Only the connect timeout lives here; the first-byte, idle and turn
deadlines are the turn loop's, so one slow model never holds a request.
Every failure becomes a :class:`ModelError` whose text the error mapper
(:mod:`stonks.assistant.errors`) turns into a plain code.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx2

from stonks.assistant.errors import ModelTimeout
from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelChunk,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolCallDelta,
    ToolSpec,
)
from stonks.assistant.model_load import LOADS, ModelLoads, load_body

#: The HTTP seam tests replace. Named here so other modules need no HTTP client.
Transport = httpx2.AsyncBaseTransport
_MAX_ERROR = 300


def root_url(base_url: str) -> str:
    """The server root: an OpenAI-style ``.../v1`` base loses its ``/v1``."""
    url = base_url.rstrip("/")
    return url[: -len("/v1")] if url.endswith("/v1") else url


def to_ollama_messages(messages: Sequence[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        item: dict[str, Any] = {"role": m.role, "content": m.content or ""}
        if m.images:
            item["images"] = [base64.b64encode(i).decode("ascii") for i in m.images]
        if m.tool_calls:
            item["tool_calls"] = [
                {"function": {"name": c.name, "arguments": dict(c.arguments)}} for c in m.tool_calls
            ]
        if m.role == "tool":
            item["tool_name"] = m.name or ""
        out.append(item)
    return out


def to_ollama_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
        }
        for t in tools
    ]


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)  # pyright: ignore[reportUnknownArgumentType]
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except ValueError:
            return {"_raw": raw}
        return value if isinstance(value, dict) else {"_raw": raw}  # pyright: ignore[reportUnknownVariableType]
    return {}


class OllamaChatModel(ChatModel):
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        num_ctx: int = 32768,
        keep_alive: str = "15m",
        connect_timeout: float = 3.0,
        options: dict[str, Any] | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = root_url(base_url)
        self.name = model
        self._num_ctx = num_ctx
        self._keep_alive = keep_alive
        self._connect = connect_timeout
        self._options = dict(options or {})
        self._transport = transport

    def __repr__(self) -> str:
        return f"OllamaChatModel(base_url={self.base_url!r}, model={self.name!r})"

    def _timeout(self) -> httpx2.Timeout:
        # read stays open: the turn loop bounds first byte and idle gaps
        return httpx2.Timeout(connect=self._connect, read=None, write=30.0, pool=5.0)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        *,
        max_tokens: int,
        temperature: float,
        think: bool = False,
    ) -> AsyncIterator[ModelChunk]:
        body: dict[str, Any] = {
            "model": self.name,
            "messages": to_ollama_messages(messages),
            "stream": True,
            "think": think,
            "keep_alive": self._keep_alive,
            "options": {
                **self._options,
                "num_ctx": self._num_ctx,
                "num_predict": max_tokens,
                "temperature": temperature,
            },
        }
        if tools:
            body["tools"] = to_ollama_tools(tools)
        text: list[str] = []
        reasoning: list[str] = []
        calls: list[ToolCall] = []
        final: dict[str, Any] = {}
        try:
            async with (
                httpx2.AsyncClient(timeout=self._timeout(), transport=self._transport) as http,
                http.stream("POST", f"{self.base_url}/api/chat", json=body) as resp,
            ):
                if resp.status_code >= 400:
                    raw = (await resp.aread()).decode("utf-8", "replace")
                    raise ModelError(
                        f"model endpoint answered HTTP {resp.status_code}: {raw[:_MAX_ERROR]}"
                    )
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    if not isinstance(data, dict):
                        raise ValueError("expected a JSON object")
                    if data.get("error"):
                        raise ModelError(f"model server error: {str(data['error'])[:_MAX_ERROR]}")
                    message = data.get("message") or {}
                    thinking = message.get("thinking") or ""
                    if thinking:
                        reasoning.append(thinking)
                        yield ReasoningDelta(thinking)
                    content = message.get("content") or ""
                    if content:
                        text.append(content)
                        yield content
                    for raw_call in message.get("tool_calls") or []:
                        fn = raw_call.get("function") or {}
                        tool_call = ToolCall(
                            str(raw_call.get("id") or f"call_{len(calls)}"),
                            str(fn.get("name", "")),
                            _arguments(fn.get("arguments")),
                        )
                        calls.append(tool_call)
                        # the chat shows the call now, not after the done line
                        yield ToolCallDelta(tool_call.id, tool_call.name)
                    if data.get("done"):
                        final = data
                        break
        except ModelError:
            raise
        except httpx2.ConnectTimeout:
            raise ModelTimeout("model_connect_timeout", self._connect) from None
        except (httpx2.TransportError, httpx2.TimeoutException) as exc:
            raise ModelError(
                f"model endpoint not reachable at {self.base_url} ({type(exc).__name__})"
            ) from None
        except ValueError as exc:
            raise ModelError(f"model endpoint sent a bad response: {exc}") from None
        if not final:
            raise ModelError("the model stream ended without a done line")
        done_reason = str(final.get("done_reason") or "stop")
        yield ModelTurn(
            text="".join(text),
            tool_calls=tuple(calls),
            finish_reason="tool_calls" if calls else done_reason,
            prompt_tokens=_int(final.get("prompt_eval_count")),
            completion_tokens=_int(final.get("eval_count")),
            reasoning="".join(reasoning),
            load_ms=_ms(final.get("load_duration")),
            eval_ms=_ms(final.get("eval_duration")),
        )

    async def loaded(self) -> bool | None:
        """Whether ``/api/ps`` lists this model (a short read, never a load)."""
        try:
            async with httpx2.AsyncClient(timeout=2.0, transport=self._transport) as http:
                resp = await http.get(f"{self.base_url}/api/ps")
            if resp.status_code != 200:
                return None
            models = resp.json().get("models") or []
        except (httpx2.HTTPError, ValueError):
            return None
        return any(m.get("name") == self.name or m.get("model") == self.name for m in models)


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) else None


def _ms(ns: Any) -> int | None:
    return int(ns / 1_000_000) if isinstance(ns, (int, float)) else None


# ---- probes ------------------------------------------------------------------------------


@dataclass
class ModelInfo:
    reachable: bool = False
    version: str | None = None
    installed: bool = False
    digest: str | None = None
    capabilities: frozenset[str] = frozenset()
    context_length: int | None = None
    loaded: bool = False
    loaded_context: int | None = None
    gpu_share: float | None = None
    vision_models: list[str] = field(default_factory=list[str])
    error: str | None = None


def version_tuple(text: str | None) -> tuple[int, ...]:
    if not text:
        return ()
    return tuple(int(p) for p in re.findall(r"\d+", text)[:3])


class OllamaProbe:
    """Short, bounded reads of the model server's state (never a generation)."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 2.0,
        transport: httpx2.AsyncBaseTransport | None = None,
        loads: ModelLoads | None = None,
    ) -> None:
        self.base_url = root_url(base_url)
        self._timeout = timeout
        self._transport = transport
        self._loads = loads if loads is not None else LOADS

    def _client(self, timeout: float | None = None) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(timeout=timeout or self._timeout, transport=self._transport)

    async def version(self) -> str | None:
        try:
            async with self._client() as http:
                resp = await http.get(f"{self.base_url}/api/version")
            if resp.status_code != 200:
                return None
            return str(resp.json().get("version") or "") or None
        except (httpx2.HTTPError, ValueError):
            return None

    async def info(self, model: str) -> ModelInfo:
        out = ModelInfo()
        try:
            async with self._client() as http:
                ver = await http.get(f"{self.base_url}/api/version")
                if ver.status_code != 200:
                    out.error = f"HTTP {ver.status_code}"
                    return out
                out.reachable = True
                out.version = str(ver.json().get("version") or "") or None
                show = await http.post(f"{self.base_url}/api/show", json={"model": model})
                if show.status_code == 200:
                    data = show.json()
                    out.installed = True
                    out.capabilities = frozenset(str(c) for c in data.get("capabilities") or [])
                    out.digest = data.get("digest") or (data.get("details") or {}).get("digest")
                    for key, value in (data.get("model_info") or {}).items():
                        if str(key).endswith(".context_length") and isinstance(value, int):
                            # a second one (a vision part) never shrinks the text window
                            out.context_length = max(out.context_length or 0, value)
                ps = await http.get(f"{self.base_url}/api/ps")
                if ps.status_code == 200:
                    for entry in ps.json().get("models") or []:
                        if entry.get("name") == model or entry.get("model") == model:
                            out.loaded = True
                            size = entry.get("size") or 0
                            vram = entry.get("size_vram") or 0
                            out.gpu_share = round(vram / size, 3) if size else None
                            out.loaded_context = entry.get("context_length")
                            out.digest = out.digest or entry.get("digest")
                if out.installed and out.digest is None:
                    # ``/api/show`` sends no digest (seen on Ollama 0.40.21) and
                    # ``/api/ps`` only that of a loaded model, so an idle model
                    # is looked up in the list (CHAT-OBS-9)
                    tags = await http.get(f"{self.base_url}/api/tags")
                    if tags.status_code == 200:
                        # a name without a tag is listed as ``name:latest``
                        names = {model, f"{model}:latest"}
                        for entry in tags.json().get("models") or []:
                            if names & {entry.get("name"), entry.get("model")}:
                                out.digest = entry.get("digest")
        except httpx2.HTTPError as exc:
            out.error = type(exc).__name__
        except ValueError:
            out.error = "bad response"
        return out

    async def _load(self, model: str, keep_alive: str, num_ctx: int) -> bool:
        # no read timeout: closing the connection makes Ollama abort the load
        timeout = httpx2.Timeout(connect=10.0, read=None, write=30.0, pool=5.0)
        try:
            async with httpx2.AsyncClient(timeout=timeout, transport=self._transport) as http:
                resp = await http.post(
                    f"{self.base_url}/api/generate",
                    json=load_body(model, num_ctx=num_ctx, keep_alive=keep_alive),
                )
            return resp.status_code == 200
        except httpx2.HTTPError:
            return False

    async def warm(
        self, model: str, keep_alive: str, *, num_ctx: int, wait_seconds: float = 120.0
    ) -> bool:
        """Load the model with no generation (an empty ``/api/generate``),
        waiting at most ``wait_seconds``. Past that the load goes on."""
        try:
            return bool(
                await self._loads.wait(
                    self.base_url,
                    model,
                    lambda: self._load(model, keep_alive, num_ctx),
                    wait_seconds,
                )
            )
        except TimeoutError:
            return False

    def start_warm(self, model: str, keep_alive: str, *, num_ctx: int) -> bool:
        """Start loading the model in the background and return at once.
        False when a load of it already runs (single flight)."""
        return self._loads.start(
            self.base_url, model, lambda: self._load(model, keep_alive, num_ctx)
        )

    def loading_since(self, model: str) -> float | None:
        """Epoch seconds a load of ``model`` started, while it runs."""
        return self._loads.since(self.base_url, model)
