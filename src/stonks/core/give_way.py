"""Long reads give way to the trading run (REQ-BOOKS-PERF-4).

The API, its jobs and its reads share one Python process, where one thread
runs at a time. A journal read of a 50,000-fill book is seconds of plain
Python, so a tick beside it waited for its turn at every step and took
several times as long. While some thread is inside :func:`comes_first`, a
loop that calls :func:`give_way` works in short slices and rests between
them, so the tick keeps nearly the whole processor::

    with comes_first():        # the production tick
        ...

    for fill in fills:         # a books read
        give_way()

With nothing running first, :func:`give_way` is one check and returns. A
read rests at most :data:`MAX_REST_SECONDS` while one tick runs, so a slow
tick never holds a read up for long. Standard library only.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager

#: Seconds of work between two rests.
SLICE_SECONDS = 0.002
#: Seconds of each rest.
REST_SECONDS = 0.05
#: The most one thread rests while the same run is first.
MAX_REST_SECONDS = 10.0

_lock = threading.Lock()
#: Threads inside :func:`comes_first`, with how deep each one is.
_first: dict[int, int] = {}
#: Counts the runs that came first, so each gets its own rest budget.
_run = 0


class _Pace(threading.local):
    run = -1
    since = 0.0
    rested = 0.0


_pace = _Pace()


@contextmanager
def comes_first() -> Generator[None]:
    """Everything that calls :func:`give_way` rests while the block runs."""
    global _run
    me = threading.get_ident()
    with _lock:
        if not _first:
            _run += 1
        _first[me] = _first.get(me, 0) + 1
    try:
        yield
    finally:
        with _lock:
            _first[me] -= 1
            if not _first[me]:
                del _first[me]


def give_way(
    *,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Rest for a moment when a run that comes first is under way and this
    thread worked for a slice. Never on the run's own thread."""
    if not _first or threading.get_ident() in _first:
        return
    now = clock()
    if _pace.run != _run:
        # the work before the run started counts as a full slice
        _pace.run, _pace.rested, _pace.since = _run, 0.0, now - SLICE_SECONDS
    if now - _pace.since < SLICE_SECONDS or _pace.rested >= MAX_REST_SECONDS:
        return
    sleep(REST_SECONDS)
    _pace.rested += REST_SECONDS
    _pace.since = clock()
