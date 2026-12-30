"""The model server behind the model slot: list, load, unload and warm models (CHAT-MODEL-1).

Chat goes through the OpenAI-compatible ``/v1`` routes
(:mod:`stonks.assistant.model`). Loading and unloading a model, and asking
which models sit in memory, use Ollama's native routes next to them:

- ``GET /api/version``: is the server up (the reachability probe)
- ``GET /api/tags``: the installed models and their size on disk
- ``GET /api/ps``: the loaded models, their size and how much is on the GPU
- ``POST /api/generate`` with no prompt: load it (``done_reason: load``)
- ``POST /api/generate`` with ``keep_alive: 0``: unload it
- ``POST /api/generate`` with a one-token prompt: the warm-up

Only :class:`stonks.assistant.slot.ModelSlot` calls this (CHAT-MODEL-1).
Every call is bounded by the timeout it is given, and every failure is one
of the :class:`ServerProblem` subclasses with a code, never a raw
transport error. Checked against Ollama 0.40.21 on 2026-12-06.

A load is the exception to the bound: Ollama aborts a load whose client
closes the connection, so the load runs in :mod:`stonks.assistant.model_load`
with no read timeout, and the bound only limits how long the caller
waits. Past it the load goes on and :class:`ServerTimeout` says so.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx2

from stonks.assistant.model_load import LOADS, LoadCeiling, ModelLoads, load_body

#: Raw error text kept for admins (``error_detail``).
_MAX_DETAIL = 500

#: Words in a load error that mean the server ran out of memory.
_OOM_WORDS = (
    "out of memory",
    "cudamalloc",
    "insufficient memory",
    "not enough memory",
    "requires more system memory",
    "unable to allocate",
    "oom",
)


class ServerProblem(Exception):
    """A model server call that failed. ``code`` is stable, ``detail`` is
    the raw cause for admins."""

    code = "server_error"

    def __init__(self, detail: str) -> None:
        super().__init__(detail[:_MAX_DETAIL])
        self.detail = detail[:_MAX_DETAIL]


class ServerUnreachable(ServerProblem):
    """The server refused or dropped the connection."""

    code = "unreachable"


class ServerTimeout(ServerProblem):
    """The server took longer than the step's bound."""

    code = "timeout"


class ModelMissing(ServerProblem):
    """The model is not installed (``ollama pull`` it)."""

    code = "not_installed"


class LoadRejected(ServerProblem):
    """The server could not load the model: a damaged file, an unknown
    format or a runner that exits."""

    code = "load_rejected"


class OutOfMemory(LoadRejected):
    """The load failed for lack of memory."""

    code = "out_of_memory"


class NotOllama(ServerProblem):
    """The endpoint answers, but not Ollama's control routes."""

    code = "not_ollama"


@dataclass(frozen=True)
class InstalledModel:
    name: str
    #: Bytes on disk.
    size: int


@dataclass(frozen=True)
class LoadedModel:
    name: str
    #: Bytes in memory.
    size: int
    #: Bytes on the GPU: below ``size`` means partly on the processor.
    size_vram: int


class ModelServer(ABC):
    """Load, unload and list models. One subclass per server kind."""

    @abstractmethod
    async def version(self, *, bound: float) -> str: ...

    @abstractmethod
    async def installed(self, *, bound: float) -> list[InstalledModel]: ...

    @abstractmethod
    async def loaded(self, *, bound: float) -> list[LoadedModel]: ...

    @abstractmethod
    async def load(self, model: str, *, bound: float) -> None: ...

    @abstractmethod
    async def unload(self, model: str, *, bound: float) -> None: ...

    @abstractmethod
    async def warm(self, model: str, *, bound: float) -> None: ...

    def loading_since(self, model: str) -> float | None:
        """Epoch seconds a load of ``model`` that outlived its caller
        started, while it still runs; None when none runs."""
        return None


def server_root(base_url: str) -> str:
    """``http://host:11434/v1`` -> ``http://host:11434``."""
    root = base_url.rstrip("/")
    return root.removesuffix("/v1")


def is_oom(text: str) -> bool:
    low = text.lower()
    return any(word in low for word in _OOM_WORDS)


class OllamaServer(ModelServer):
    """Ollama's native routes over HTTP."""

    def __init__(
        self,
        base_url: str,
        *,
        num_ctx: int,
        keep_alive: str,
        api_key: str | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
        loads: ModelLoads | None = None,
    ) -> None:
        self.root = server_root(base_url)
        self._num_ctx = num_ctx
        self._keep_alive = keep_alive
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._transport = transport
        self._loads = loads if loads is not None else LOADS

    async def _call(
        self,
        method: str,
        path: str,
        *,
        bound: float | None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        # bound None: no read timeout (a load, which must never be cut short)
        timeout = (
            httpx2.Timeout(bound)
            if bound is not None
            else httpx2.Timeout(connect=10.0, read=None, write=30.0, pool=5.0)
        )
        try:
            async with httpx2.AsyncClient(timeout=timeout, transport=self._transport) as http:
                resp = await http.request(
                    method, f"{self.root}{path}", json=body, headers=self._headers
                )
        except httpx2.TimeoutException as exc:
            raise ServerTimeout(f"{method} {path}: no answer within {bound:g} s") from exc
        except httpx2.TransportError as exc:
            raise ServerUnreachable(f"{method} {path}: {type(exc).__name__}: {exc}") from exc
        text = resp.text
        if resp.status_code == 404 and method == "GET":
            raise NotOllama(f"GET {path} answered 404: {text[:200]}")
        try:
            data = resp.json()
        except ValueError:
            data = None
        error = data.get("error") if isinstance(data, dict) else None
        if resp.status_code >= 400 or error:
            message = str(error or text or f"HTTP {resp.status_code}")
            if resp.status_code == 404 or "not found" in message.lower():
                raise ModelMissing(message)
            if is_oom(message):
                raise OutOfMemory(message)
            if path == "/api/generate":
                raise LoadRejected(message)
            raise ServerProblem(f"{method} {path}: HTTP {resp.status_code}: {message}")
        if data is None:
            raise NotOllama(f"{method} {path}: not JSON: {text[:200]}")
        return data

    async def version(self, *, bound: float) -> str:
        data = await self._call("GET", "/api/version", bound=bound)
        if not isinstance(data, dict) or "version" not in data:
            raise NotOllama(f"GET /api/version: unexpected answer {str(data)[:200]}")
        return str(data["version"])

    async def installed(self, *, bound: float) -> list[InstalledModel]:
        data = await self._call("GET", "/api/tags", bound=bound)
        return [
            InstalledModel(name=str(m.get("name") or m.get("model")), size=int(m.get("size") or 0))
            for m in _models(data)
        ]

    async def loaded(self, *, bound: float) -> list[LoadedModel]:
        data = await self._call("GET", "/api/ps", bound=bound)
        return [
            LoadedModel(
                name=str(m.get("name") or m.get("model")),
                size=int(m.get("size") or 0),
                size_vram=int(m.get("size_vram") or 0),
            )
            for m in _models(data)
        ]

    def _load_body(self, model: str) -> dict[str, Any]:
        return load_body(model, num_ctx=self._num_ctx, keep_alive=self._keep_alive)

    async def load(self, model: str, *, bound: float) -> None:
        """Load ``model``, waiting at most ``bound`` seconds. The load runs
        on past the bound (and past a cancelled caller): Ollama would abort
        it if the connection closed."""

        async def go() -> Any:
            return await self._call(
                "POST", "/api/generate", bound=None, body=self._load_body(model)
            )

        try:
            await self._loads.wait(self.root, model, go, bound)
        except LoadCeiling as exc:
            raise ServerTimeout(f"POST /api/generate: {exc}") from exc
        except TimeoutError as exc:
            raise ServerTimeout(
                f"POST /api/generate: still loading after {bound:g} s; the load goes on"
            ) from exc

    def loading_since(self, model: str) -> float | None:
        """Epoch seconds a load of ``model`` started, while it runs."""
        return self._loads.since(self.root, model)

    async def unload(self, model: str, *, bound: float) -> None:
        try:
            await self._call(
                "POST", "/api/generate", bound=bound, body={"model": model, "keep_alive": 0}
            )
        except ModelMissing:
            return  # nothing to unload

    async def warm(self, model: str, *, bound: float) -> None:
        body = self._load_body(model)
        await self._call(
            "POST",
            "/api/generate",
            bound=bound,
            body={
                **body,
                "prompt": "Reply with OK.",
                "stream": False,
                "think": False,
                "options": {**body["options"], "num_predict": 1},
            },
        )


def _models(data: Any) -> list[dict[str, Any]]:
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        raise NotOllama(f"expected a models list, got {str(data)[:200]}")
    return [m for m in models if isinstance(m, dict)]
