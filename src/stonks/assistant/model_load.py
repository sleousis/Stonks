"""Model loads that run to the end, one per server and model, and the body
every load sends (:func:`load_body`).

Ollama aborts a load when its client closes the connection ("client
connection closed before llama-server finished loading, aborting load").
A caller with a 90 s bound on a slow disk therefore cancelled every load
it started, and the next one started from zero (incident 2026-12-08: a
7 GB model behind Windows Update took longer than 90 s, and never loaded).

:class:`ModelLoads` runs each load as its own task with no read timeout:

- one load per ``(server root, model)`` at a time; a second caller (the
  warm-up, a turn's switch) joins the one already running
- a caller waits within its own bound; past it, or when it is cancelled,
  the load goes on, so the next caller finds it further along or done
- the load itself has a long ceiling (``ceiling_seconds``), so a hung
  server still ends in a clear failure, never a silent hang (P49)

The tasks belong to the running event loop; a load left from a closed
loop (tests) counts as not running.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

#: The longest one load may take before it is given up (and aborted).
DEFAULT_CEILING_SECONDS = 1800.0


def load_body(model: str, *, num_ctx: int, keep_alive: str) -> dict[str, Any]:
    """The ``/api/generate`` body that loads ``model`` as the chat uses it.
    Without ``num_ctx`` Ollama picks its own window, 4k on a card under
    24 GB, and loads the model again when the chat asks for its own."""
    return {"model": model, "keep_alive": keep_alive, "options": {"num_ctx": num_ctx}}


class LoadCeiling(TimeoutError):
    """The load passed the ceiling and was given up."""


@dataclass
class _Load:
    task: asyncio.Task[Any]
    started_wall: float


class ModelLoads:
    def __init__(self, *, ceiling_seconds: float = DEFAULT_CEILING_SECONDS) -> None:
        self.ceiling_seconds = ceiling_seconds
        self._loads: dict[tuple[str, str], _Load] = {}

    def _live(self, root: str, model: str) -> _Load | None:
        load = self._loads.get((root, model))
        if load is None:
            return None
        task = load.task
        if task.done() or task.get_loop().is_closed():
            self._loads.pop((root, model), None)
            return None
        try:
            if task.get_loop() is not asyncio.get_running_loop():
                return None
        except RuntimeError:
            pass
        return load

    def running(self, root: str, model: str) -> bool:
        return self._live(root, model) is not None

    def since(self, root: str, model: str) -> float | None:
        """Epoch seconds the running load started, or None."""
        load = self._live(root, model)
        return load.started_wall if load else None

    def start(self, root: str, model: str, load: Callable[[], Awaitable[Any]]) -> bool:
        """Start ``load`` unless one runs for this model. True when it started."""
        if self._live(root, model) is not None:
            return False
        self._task(root, model, load)
        return True

    def _task(self, root: str, model: str, load: Callable[[], Awaitable[Any]]) -> asyncio.Task[Any]:
        existing = self._live(root, model)
        if existing is not None:
            return existing.task
        ceiling = self.ceiling_seconds

        async def bounded() -> Any:
            try:
                return await asyncio.wait_for(load(), ceiling)
            except TimeoutError as exc:
                raise LoadCeiling(f"the load passed its {ceiling:g} s ceiling") from exc

        task = asyncio.get_running_loop().create_task(bounded(), name=f"model-load:{model}")
        key = (root, model)
        self._loads[key] = _Load(task, time.time())

        def forget(t: asyncio.Task[Any]) -> None:
            current = self._loads.get(key)
            if current is not None and current.task is t:
                self._loads.pop(key, None)
            if not t.cancelled():
                t.exception()  # retrieved: a failed warm-up never logs "never retrieved"

        task.add_done_callback(forget)
        return task

    async def wait(
        self, root: str, model: str, load: Callable[[], Awaitable[Any]], bound: float
    ) -> Any:
        """Join (or start) the load and wait at most ``bound`` seconds.

        Raises :class:`TimeoutError` past the bound; the load goes on. A
        cancelled caller leaves the load running too."""
        task = self._task(root, model, load)
        return await asyncio.wait_for(asyncio.shield(task), bound)

    async def join(self, root: str, model: str) -> None:
        """Wait for the running load to end (tests); never raises its error."""
        load = self._live(root, model)
        if load is not None:
            await asyncio.wait({load.task})


#: The app's loads: the warm-up, the slot's switches and turns share them.
LOADS = ModelLoads()
