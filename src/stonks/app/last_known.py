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
    #: Seconds the running read has taken so far (``None``: none runs).
    running_seconds: float | None = None


@dataclass
class _Run:
    """One read: set ``done`` when it ends, with ``error`` when it failed."""

    done: threading.Event
    error: BaseException | None = None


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
        #: The last read's failure, kept until a read succeeds (``peek``).
        self._failed: str | None = None
        self._running: threading.Thread | None = None
        self._started_at: float | None = None
        #: The current or last read; each caller keeps the one it waits for,
        #: so a read started meanwhile never hides that read's failure.
        self._run = _Run(threading.Event())
        self._run.done.set()

    def get(self, read: Callable[[], T], *, fresh_for: float = 0.0) -> Reading[T]:
        """Start ``read`` unless one runs, wait up to ``wait_seconds`` for
        it, then return what is known. A failed read raises when nothing
        is known yet; with an older value it is served with ``error``.
        A value read less than ``fresh_for`` seconds ago is served without
        a new read."""
        with self._lock:
            if self._fresh(fresh_for):
                assert self._read_at is not None  # set by _fresh
                return Reading(
                    value=self._value,
                    age_seconds=max(0.0, self._clock() - self._read_at),
                    refreshing=False,
                )
            self._begin(read)
            run = self._run
        finished = run.done.wait(self._wait)
        with self._lock:
            if not finished:
                _log.warning("last_known.slow_read", read=self._name, wait_seconds=self._wait)
            error = run.error if finished else None
            if error is not None and self._value is None:
                raise error
            age = None if self._read_at is None else max(0.0, self._clock() - self._read_at)
            return Reading(
                value=self._value,
                age_seconds=age,
                refreshing=not finished,
                error=str(error) if error is not None else None,
            )

    def start(self, read: Callable[[], T], *, fresh_for: float = 0.0) -> bool:
        """Start ``read`` in the background unless one runs or the value is
        younger than ``fresh_for``, and return at once (no wait, no log).
        True when a read runs now. Read the result later with :meth:`peek`."""
        with self._lock:
            if self._fresh(fresh_for):
                return False
            self._begin(read)
            return True

    def _fresh(self, fresh_for: float) -> bool:
        """Under the lock: the last read succeeded less than ``fresh_for``
        seconds ago and none runs."""
        return (
            self._running is None
            and self._read_at is not None
            and self._failed is None
            and self._clock() - self._read_at < fresh_for
        )

    def _begin(self, read: Callable[[], T]) -> None:
        """Under the lock: start a read thread unless one runs."""
        if self._running is not None:
            return
        self._started_at = self._clock()
        self._run = _Run(threading.Event())
        self._running = threading.Thread(
            target=self._refresh,
            args=(read, self._run),
            name=f"stonks-refresh-{self._name}",
            daemon=True,
        )
        self._running.start()

    def peek(self) -> Reading[T]:
        """What is known now, without starting a read. ``refreshing`` is
        set only once a read has run longer than ``wait_seconds``, that is
        while callers are being served the last value; ``error`` is the
        last read's failure until a read succeeds."""
        with self._lock:
            now = self._clock()
            running = (
                None
                if self._running is None or self._started_at is None
                else max(0.0, now - self._started_at)
            )
            return Reading(
                value=self._value,
                age_seconds=None if self._read_at is None else max(0.0, now - self._read_at),
                refreshing=running is not None and running > self._wait,
                error=self._failed,
                running_seconds=running,
            )

    def wait_idle(self, timeout: float) -> bool:
        """Tests: wait for a running read to end."""
        return self._run.done.wait(timeout)

    def _refresh(self, read: Callable[[], T], run: _Run) -> None:
        try:
            value = read()
        except BaseException as exc:  # handed to the waiting callers, and always logged
            with self._lock:
                run.error = exc
                self._failed = str(exc) or type(exc).__name__
                self._running = None
                self._started_at = None
            # a caller that stopped waiting never sees it: the log does
            _log.warning("last_known.read_failed", read=self._name, error=self._failed)
        else:
            with self._lock:
                self._value = value
                self._read_at = self._clock()
                self._failed = None
                self._running = None
                self._started_at = None
        finally:
            run.done.set()
