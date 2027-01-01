"""The model scheduler: one model call at a time (design section 6.1).

A local model server serves one request at a time (``OLLAMA_NUM_PARALLEL=1``),
so calls wait here in priority classes: chat turns on a live portfolio during
the pre-open rush (CHAT-MKT-7), other chat turns, then briefings
and research, then titles and summaries (CHAT-FAIL-10, CHAT-FAIL-29).
First in, first out inside a class. A waiter hears its position every time
it changes; a cancelled waiter (Stop) leaves the line at once.
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Literal

import anyio

from stonks.assistant.errors import ModelUnavailable
from stonks.logging import get_logger

_log = get_logger(__name__)

Priority = Literal["live_rush", "interactive", "briefing", "research", "title"]
#: ``live_rush``: a chat turn on a live portfolio during the pre-open rush
#: goes ahead of other chat turns (CHAT-MKT-7).
RANK: dict[str, int] = {
    "live_rush": -1,
    "interactive": 0,
    "briefing": 1,
    "research": 1,
    "title": 2,
}

#: Called with the number of calls ahead of this one.
PositionCallback = Callable[[int], None]
#: How often a call on another event loop looks whether its place came.
_POLL_SECONDS = 0.1


@dataclass(order=True)
class _Waiter:
    rank: int
    order: int
    event: anyio.Event = field(compare=False)
    on_position: PositionCallback | None = field(compare=False, default=None)
    last_position: int = field(compare=False, default=-1)
    owner: str = field(compare=False, default="")

    @property
    def of_a_person(self) -> bool:
        """A chat turn, in the opening rush (CHAT-MKT-7) or not."""
        return self.rank <= RANK["interactive"]


class ModelScheduler:
    def __init__(self, slots: int = 1) -> None:
        self._slots = slots
        self._busy = 0
        self._waiting: list[_Waiter] = []
        self._order = itertools.count()
        self.running_owners: list[str] = []
        #: Set when a person's call starts waiting (see until_interactive_waits).
        self._interactive_seen: list[anyio.Event] = []

    @property
    def depth(self) -> int:
        """Calls waiting (for the queue depth metric)."""
        return len(self._waiting)

    def interactive_waiting(self) -> bool:
        """A person's call waits for the slot: a title gives way (CHAT-FAIL-29)."""
        return any(w.of_a_person for w in self._waiting)

    async def until_interactive_waits(self) -> None:
        """Return once a person's call waits for the slot (CHAT-FAIL-29)."""
        if self.interactive_waiting():
            return
        seen = anyio.Event()
        self._interactive_seen.append(seen)
        try:
            await seen.wait()
        finally:
            if seen in self._interactive_seen:
                self._interactive_seen.remove(seen)

    def busy_for_other(self, owner: str) -> bool:
        """A call of another person runs or waits (warm-up must not cut in)."""
        return any(o != owner for o in self.running_owners) or any(
            w.owner != owner for w in self._waiting
        )

    @asynccontextmanager
    async def slot(
        self,
        priority: Priority = "interactive",
        *,
        on_position: PositionCallback | None = None,
        owner: str = "",
    ) -> AsyncIterator[None]:
        waiter = _Waiter(RANK[priority], next(self._order), anyio.Event(), on_position, owner=owner)
        if self._busy < self._slots and not self._waiting:
            self._busy += 1
        else:
            try:
                self._waiting.append(waiter)
                self._waiting.sort()
                self._announce()
                if waiter.of_a_person:
                    for seen in self._interactive_seen:
                        seen.set()
                await waiter.event.wait()
            except BaseException:
                # cancelled while waiting: leave the line, or pass the slot on
                if waiter in self._waiting:
                    self._waiting.remove(waiter)
                    self._announce()
                else:
                    self._release()
                raise
        self.running_owners.append(owner)
        try:
            yield
        finally:
            if owner in self.running_owners:
                self.running_owners.remove(owner)
            self._release()

    def _release(self) -> None:
        if self._waiting:
            nxt = self._waiting.pop(0)
            nxt.event.set()  # the slot passes on; busy stays the same
            self._announce()
        else:
            self._busy -= 1

    def _announce(self) -> None:
        """Tell each waiter its new place. A place that cannot be told (the
        news is a state write) is logged and skipped: it never fails a call,
        its own or the one that just ended."""
        for position, waiter in enumerate(self._waiting):
            ahead = position + self._busy
            if waiter.on_position is not None and ahead != waiter.last_position:
                waiter.last_position = ahead
                try:
                    waiter.on_position(ahead)
                except Exception as exc:
                    _log.warning("assistant.queue_position_failed", error=str(exc))


@asynccontextmanager
async def place_from_outside(
    scheduler: ModelScheduler,
    loop: asyncio.AbstractEventLoop | None,
    priority: Priority,
    *,
    limit: float,
) -> AsyncIterator[None]:
    """A place in the line for a call that runs on another event loop (the
    research loop runs in a job's thread). The line belongs to the server's
    ``loop``, so a task there waits and holds the place, and ending the task
    gives it back. Without a server loop nobody else asks the model, so there
    is no line. :class:`ModelUnavailable` after ``limit`` seconds."""
    if loop is None or loop.is_closed():
        yield
        return
    granted = False

    async def hold() -> None:
        nonlocal granted
        async with scheduler.slot(priority):
            granted = True
            await asyncio.Event().wait()

    task = asyncio.run_coroutine_threadsafe(hold(), loop)
    try:
        with anyio.move_on_after(limit):
            while not granted and not task.done():  # noqa: ASYNC110 - another loop's news
                await anyio.sleep(_POLL_SECONDS)
        if not granted:
            raise ModelUnavailable("wait_timeout", "Its turn did not come in time")
        yield
    finally:
        task.cancel()
