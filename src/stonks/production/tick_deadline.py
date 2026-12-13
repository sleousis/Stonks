"""A time limit for each phase of a tick (REQ-PORT-TICK-10, P49).

Every broker adapter bounds its own calls (a request that gets no answer
raises), and a raised call already ends its book. A lake query has no limit
of its own, so a :class:`TickDeadline` gives one to the block that reads:

- past the limit a watcher thread interrupts the query running on the
  tick's lake connection, again and again until the block ends, so no read
  can hold the tick;
- :meth:`TickDeadline.check` raises :class:`TickTimeoutError` past the
  limit. The tick calls it before each step that decides, records or sends,
  so a book past its limit sends nothing more, even when the interrupted
  read was caught on the way.

Nothing runs on after the block: the work stays in the tick's own thread,
so a book reported as ``error`` can never place an order afterwards.
"""

from __future__ import annotations

import threading
import time
from types import TracebackType
from typing import Any, Protocol, Self

from stonks.logging import get_logger

_log = get_logger(__name__)

#: Seconds between two interrupts while a block past its limit winds down.
_REPEAT_SECONDS = 0.05


class TickTimeoutError(TimeoutError):
    """A phase of the tick ran past its time limit."""


class _Interruptible(Protocol):
    def interrupt(self) -> None: ...


class TickDeadline:
    """Bound a block to ``seconds``; ``what`` names it in the message."""

    def __init__(self, lake: _Interruptible, seconds: float, what: str, setting: str) -> None:
        self._lake = lake
        self._seconds = seconds
        self._what = what
        self._setting = setting
        self._ends = float("inf")
        self._done = threading.Event()
        self._watcher: threading.Thread | None = None

    @property
    def expired(self) -> bool:
        return time.monotonic() >= self._ends

    def check(self) -> None:
        """Raise :class:`TickTimeoutError` when the limit has passed."""
        if self.expired:
            raise self._error()

    def _error(self) -> TickTimeoutError:
        return TickTimeoutError(
            f"{self._what} took longer than {self._seconds:g} s and was stopped"
            f" ([production] {self._setting})"
        )

    def _watch(self) -> None:
        if self._done.wait(self._seconds):
            return
        _log.warning("tick.timeout", what=self._what, seconds=self._seconds)
        while not self._done.is_set():
            self._lake.interrupt()
            self._done.wait(_REPEAT_SECONDS)

    def __enter__(self) -> Self:
        self._ends = time.monotonic() + self._seconds
        self._watcher = threading.Thread(target=self._watch, name="tick-deadline", daemon=True)
        self._watcher.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        # joined, so no interrupt can reach what runs after the block
        self._done.set()
        if self._watcher is not None:
            self._watcher.join()
        if not isinstance(exc, Exception) or isinstance(exc, TickTimeoutError):
            return
        if self.expired and _is_interrupt(exc):
            raise self._error() from exc


def _is_interrupt(exc: BaseException | None) -> bool:
    """``exc`` (or what caused it) is a read the watcher stopped."""
    import duckdb

    seen: Any = exc
    while seen is not None:
        if isinstance(seen, duckdb.InterruptException):
            return True
        seen = seen.__cause__ or seen.__context__
    return False
