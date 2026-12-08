"""A fake Ollama behind the :class:`~stonks.assistant.model_server.ModelServer`
seam, for hermetic tests of the model slot (CHAT-MODEL-37): every bad case
of a switch can be set up, nothing listens on a socket."""

from __future__ import annotations

import asyncio
import time

from stonks.assistant.model_server import (
    InstalledModel,
    LoadedModel,
    ModelServer,
    NotOllama,
    ServerTimeout,
    ServerUnreachable,
)

GEMMA = "gemma4:12b-it-q4_K_M"
QWEN = "qwen3.5:9b-q4_K_M"
GB = 1024**3


class FakeOllama(ModelServer):
    """Ollama's control routes in memory, with every failure on a switch."""

    def __init__(self) -> None:
        self.installed_models: dict[str, int] = {GEMMA: 8 * GB, QWEN: 6 * GB}
        self.loaded_models: list[LoadedModel] = []
        self.calls: list[tuple[str, str]] = []
        self.down = False
        self.not_ollama = False
        self.ps_hangs = False
        self.load_seconds = 0.05
        self.load_error: dict[str, Exception] = {}
        self.vram_share = 1.0
        #: models an unload does not remove (a second model left loaded)
        self.sticky: set[str] = set()
        #: another client loads this model right after each load
        self.sneaks_in: str | None = None
        #: a model that sneaked in will not unload
        self.sneak_sticks = False
        self._sneaked: set[str] = set()
        #: a load past its bound goes on in the background (the real server's
        #: loads are never cut short, stonks.assistant.model_load)
        self.load_goes_on = False
        self._loading: dict[str, float] = {}
        #: another client is loading this model: ``/api/ps`` answers only
        #: when that load ends, as Ollama's does (model, monotonic end)
        self.outside_load: tuple[str, float] | None = None

    async def version(self, *, bound: float) -> str:
        self.calls.append(("version", ""))
        if self.not_ollama:
            raise NotOllama("404")
        if self.down:
            raise ServerUnreachable("connection refused")
        return "0.40.21"

    async def installed(self, *, bound: float) -> list[InstalledModel]:
        self.calls.append(("tags", ""))
        if self.not_ollama:
            raise NotOllama("404")
        if self.down:
            raise ServerUnreachable("connection refused")
        return [InstalledModel(n, s) for n, s in self.installed_models.items()]

    async def loaded(self, *, bound: float) -> list[LoadedModel]:
        self.calls.append(("ps", ""))
        if self.not_ollama:
            raise NotOllama("404")
        if self.down:
            raise ServerUnreachable("connection refused")
        if self.ps_hangs:
            await asyncio.sleep(bound)
            raise ServerTimeout(f"no answer within {bound} s")
        if self.outside_load is not None:
            model, ends = self.outside_load
            left = ends - time.monotonic()
            if left > bound:
                await asyncio.sleep(bound)
                raise ServerTimeout(f"no answer within {bound} s")
            await asyncio.sleep(max(0.0, left))
            self.outside_load = None
            self.holds(*[m.name for m in self.loaded_models], model)
        return list(self.loaded_models)

    def loading_since(self, model: str) -> float | None:
        return self._loading.get(model) if self.load_goes_on else None

    def load_outside(self, model: str, seconds: float) -> None:
        """Another client (a warm-up) loads ``model`` for ``seconds``."""
        self.outside_load = (model, time.monotonic() + seconds)

    async def load(self, model: str, *, bound: float) -> None:
        self.calls.append(("load", model))
        if self.load_seconds > bound:
            await asyncio.sleep(bound)
            if self.load_goes_on:
                self._loading[model] = time.time()
            raise ServerTimeout(f"no answer within {bound} s")
        self._loading.pop(model, None)
        await asyncio.sleep(self.load_seconds)
        error = self.load_error.get(model)
        if error is not None:
            raise error
        size = self.installed_models[model]
        self.loaded_models.append(LoadedModel(model, size, int(size * self.vram_share)))
        if self.sneaks_in and self.sneaks_in != model:
            other = self.installed_models[self.sneaks_in]
            self.loaded_models.append(LoadedModel(self.sneaks_in, other, other))
            self._sneaked.add(self.sneaks_in)

    async def unload(self, model: str, *, bound: float) -> None:
        self.calls.append(("unload", model))
        if model not in self.sticky and not (self.sneak_sticks and model in self._sneaked):
            self.loaded_models = [m for m in self.loaded_models if m.name != model]

    async def warm(self, model: str, *, bound: float) -> None:
        self.calls.append(("warm", model))

    def holds(self, *models: str) -> None:
        self.loaded_models = [
            LoadedModel(m, self.installed_models[m], self.installed_models[m]) for m in models
        ]

    def did(self, kind: str) -> list[str]:
        return [m for k, m in self.calls if k == kind]
