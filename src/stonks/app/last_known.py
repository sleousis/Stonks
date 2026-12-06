"""A possibly slow read, time-bounded and served from its last known value
(P49).

Every ``get`` tries a fresh read on one background thread and waits for it
at most ``wait_seconds``. A read that is slower (a cold disk, a lock) keeps
going on its own, and the caller gets the last value read, with its age and
``refreshing=True``, instead of waiting. Callers that arrive while a read
runs join it: there is one refresh at a time however many requests poll, so
API worker threads never pile up behind a stalled read.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from stonks.logging import get_logger

_log = get_logger(__name__)


@dataclass(frozen=True)
class Reading[T]:
    #: The last value read (``None``: no read has finished yet).
    value: T | None
    #: Seconds since ``value`` was read (``None`` with no value).
    age_seconds: float | None
    #: A read is still running: ``value`` may be out of date.
    refreshing: bool
    #: Why the last read failed, when it did and an older value is served.
    error: str | None = None


class LastKnown[T]:
    def __init__(
        self,
        name: str,
        *,
        wait_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._name = name
        self._wait = wait_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._value: T | None = None
        self._read_at: float | None = None
        self._error: BaseException | None = None
        self._running: threading.Thread | None = None
        self._done = threading.Event()
        self._done.set()

    def get(self, read: Callable[[], T]) -> Reading[T]:
        """Start ``read`` unless one runs, wait up to ``wait_seconds`` for
        it, then return what is known. A failed read raises when nothing
        is known yet; with an older value it is served with ``error``."""
        with self._lock:
            if self._running is None:
                self._done = threading.Event()
                self._error = None
                self._running = threading.Thread(
                    target=self._refresh,
                    args=(read, self._done),
                    name=f"stonks-refresh-{self._name}",
                    daemon=True,
                )
                self._running.start()
            done = self._done
        finished = done.wait(self._wait)
        with self._lock:
            if not finished:
                _log.warning("last_known.slow_read", read=self._name, wait_seconds=self._wait)
            error = self._error if finished else None
            if error is not None and self._value is None:
                raise error
            age = None if self._read_at is None else max(0.0, self._clock() - self._read_at)
            return Reading(
                value=self._value,
                age_seconds=age,
                refreshing=not finished,
                error=str(error) if error is not None else None,
            )

    def wait_idle(self, timeout: float) -> bool:
        """Tests: wait for a running read to end."""
        return self._done.wait(timeout)

    def _refresh(self, read: Callable[[], T], done: threading.Event) -> None:
        try:
            value = read()
        except BaseException as exc:  # handed to the caller, or logged with a stale value
            with self._lock:
                self._error = exc
                self._running = None
            if self._value is not None:
                _log.warning("last_known.read_failed", read=self._name, error=str(exc))
        else:
            with self._lock:
                self._value = value
                self._read_at = self._clock()
                self._running = None
        finally:
            done.set()
