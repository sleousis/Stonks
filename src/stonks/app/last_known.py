"""A possibly slow read, time-bounded and served from its last known value
(P49).

Every ``get`` tries a fresh read on one background thread and waits for it
at most ``wait_seconds``. A read that is slower (a cold disk, a lock) keeps
going on its own, and the caller gets the last value read, with its age and
``refreshing=True``, instead of waiting. Callers that arrive while a read
runs join it: there is one refresh at a time however many requests poll, so
API worker threads never pile up behind a stalled read.

Three helpers share the rule "one read at a time":

- :class:`LastKnown` is one value. Use it for a cache a service owns.
- :class:`SlowReads` is many named values by key (a route and its filters).
  ``api/slow_reads.py`` puts a route behind it.
- :class:`SingleFlight` and :class:`AsyncSingleFlight` have no last value:
  callers of the same key share one run and its answer.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from typing import Any

from stonks.app.errors import AppError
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

    def get(
        self,
        read: Callable[[], T],
        *,
        fresh_for: float = 0.0,
        wait_seconds: float | None = None,
    ) -> Reading[T]:
        """Start ``read`` unless one runs, wait up to ``wait_seconds`` for
        it, then return what is known. A failed read raises when nothing
        is known yet; with an older value it is served with ``error``.
        A value read less than ``fresh_for`` seconds ago is served without
        a new read. ``wait_seconds`` replaces this reader's own wait."""
        wait = self._wait if wait_seconds is None else wait_seconds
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
        finished = run.done.wait(wait)
        with self._lock:
            if not finished:
                _log.warning("last_known.slow_read", read=self._name, wait_seconds=wait)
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


# ---- many values by key ------------------------------------------------------------

#: How long a request waits for a slow read before it gets the last known
#: value (``[api] slow_read_wait_seconds``).
SLOW_READ_WAIT_SECONDS = 3.0
#: Values kept per named read (one per person and filter).
SLOW_READ_KEYS = 64
#: A last value older than this is not served any more: the caller gets
#: "busy" instead of figures from hours ago.
SLOW_READ_MAX_AGE_SECONDS = 3600.0
#: Reads of one name that may run at the same time. The next one is
#: answered from its last value, or "busy", without a new thread.
SLOW_READ_RUNS = 8


class StillReading(AppError):
    """503 ``still_reading``: the source is slow and nothing is known yet. The read
    goes on, so a retry in a moment usually gets the answer."""

    title = "Busy"
    code = "still_reading"
    http_status = 503

    def __init__(self, what: str = "this") -> None:
        super().__init__(f"{what} is still being read, try again in a moment")
        self.headers = {"Retry-After": "5"}


@dataclass(frozen=True)
class _Refused:
    """A read that answered with a plain refusal (not found, not allowed).
    That is an answer: an older value must never be served over it."""

    error: AppError


class SlowReads:
    """Named, keyed :class:`LastKnown` values behind one bound. ``wait`` is
    read on every call, so a changed setting applies at once. A key must
    hold everything the answer depends on, the person included."""

    def __init__(
        self,
        wait: Callable[[], float] = lambda: SLOW_READ_WAIT_SECONDS,
        *,
        max_keys: int = SLOW_READ_KEYS,
        max_runs: int = SLOW_READ_RUNS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._wait = wait
        self._max_keys = max_keys
        self._max_runs = max_runs
        self._clock = clock
        self._lock = threading.Lock()
        self._names: dict[str, OrderedDict[Hashable, LastKnown[Any]]] = {}

    def read[T](
        self, name: str, key: Hashable, fn: Callable[[], T], *, what: str = "this"
    ) -> Reading[T]:
        """``fn()`` within the bound, else the last value for ``key`` with
        its age. Raises :class:`StillReading` with no value yet, the
        :class:`AppError` a refusal raised, and the error of a first read
        that failed."""

        def run() -> T | _Refused:
            try:
                return fn()
            except AppError as exc:
                return _Refused(exc)

        cache, may_run = self._cache(name, key)
        reading = cache.get(run, wait_seconds=self._wait()) if may_run else cache.peek()
        value = reading.value
        if isinstance(value, _Refused):
            raise value.error
        age = reading.age_seconds
        current = may_run and not reading.refreshing and reading.error is None
        if age is None or (not current and age > SLOW_READ_MAX_AGE_SECONDS):
            raise StillReading(what)
        if not may_run:
            return Reading(value, age, refreshing=True, error=reading.error)
        return reading

    def wait_idle(self, timeout: float) -> bool:
        """Tests: wait for every running read to end."""
        with self._lock:
            caches = [c for keys in self._names.values() for c in keys.values()]
        return all(c.wait_idle(timeout) for c in caches)

    def _cache(self, name: str, key: Hashable) -> tuple[LastKnown[Any], bool]:
        """The reader for ``key`` and whether it may start a read now."""
        with self._lock:
            keys = self._names.setdefault(name, OrderedDict())
            running = {k for k, c in keys.items() if c.peek().running_seconds is not None}
            cache = keys.get(key)
            if cache is None:
                cache = LastKnown(name, wait_seconds=SLOW_READ_WAIT_SECONDS, clock=self._clock)
                if len(running) >= self._max_runs:
                    return cache, False  # not kept: nothing was read for it
                keys[key] = cache
            keys.move_to_end(key)
            for old in [k for k in keys if k not in running and k != key]:
                if len(keys) <= self._max_keys:
                    break
                del keys[old]
            return cache, key in running or len(running) < self._max_runs


# ---- one run per key, no last value -------------------------------------------------


@dataclass
class _Flight:
    done: threading.Event
    value: Any = None
    error: BaseException | None = None


class SingleFlight[T]:
    """Callers of the same key share one run. The first caller runs it on
    its own thread; the others wait, starting nothing, at most
    ``wait_seconds``, then get :class:`StillReading`."""

    def __init__(self, *, wait_seconds: float) -> None:
        self._wait = wait_seconds
        self._lock = threading.Lock()
        self._flights: dict[Hashable, _Flight] = {}

    def run(
        self,
        key: Hashable,
        fn: Callable[[], T],
        *,
        what: str = "this",
        poll: Callable[[], object] | None = None,
    ) -> T:
        """``fn()``, or the answer of the run already going for ``key``. An
        ordinary error is shared too. A run that was cancelled is not: a
        waiting caller then runs it itself. ``poll`` is called about every
        second while waiting (a job's cancel check) and takes away the
        time limit, because a job may wait as long as its own timeout."""
        deadline = time.monotonic() + self._wait
        while True:
            with self._lock:
                flight = self._flights.get(key)
                mine = flight is None
                if flight is None:
                    flight = self._flights[key] = _Flight(threading.Event())
            if mine:
                return self._lead(key, flight, fn)
            while not flight.done.wait(min(1.0, max(0.0, deadline - time.monotonic()))):
                if poll is not None:
                    poll()
                    deadline = time.monotonic() + self._wait
                elif time.monotonic() >= deadline:
                    raise StillReading(what)
            if flight.error is None:
                return flight.value
            if isinstance(flight.error, Exception):
                raise flight.error

    def _lead(self, key: Hashable, flight: _Flight, fn: Callable[[], T]) -> T:
        try:
            flight.value = fn()
            return flight.value
        except BaseException as exc:
            flight.error = exc
            raise
        finally:
            with self._lock:
                self._flights.pop(key, None)
            flight.done.set()


class AsyncSingleFlight:
    """The same for coroutines. The run is its own task, so a caller that
    leaves (a closed tab, a time limit) never cancels it for the others."""

    def __init__(self) -> None:
        self._tasks: dict[tuple[int, Hashable], asyncio.Task[Any]] = {}

    async def run[T](self, key: Hashable, fn: Callable[[], Awaitable[T]]) -> T:
        # one loop per server; a test or a job may bring its own
        slot = (id(asyncio.get_running_loop()), key)
        task = self._tasks.get(slot)
        if task is None or task.done():

            async def lead() -> T:
                return await fn()

            task = asyncio.get_running_loop().create_task(lead())
            self._tasks[slot] = task
            task.add_done_callback(lambda done: self._ended(slot, done))
        return await asyncio.shield(task)

    def _ended(self, slot: tuple[int, Hashable], task: asyncio.Task[Any]) -> None:
        if self._tasks.get(slot) is task:
            del self._tasks[slot]
        if not task.cancelled() and task.exception() is not None:
            _log.debug("single_flight.failed", error=str(task.exception()))
