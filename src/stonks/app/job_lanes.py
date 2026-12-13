"""A job lane that serves trading work first (REQ-OPS-SCHED-20).

Each lock name of the :class:`~stonks.app.jobs.JobRunner` (``lake_write``,
``tick``) runs its work one item at a time on one worker thread. A plain
``ThreadPoolExecutor`` serves that work in arrival order, so a trading
ingest queued behind a lab ensure or a universe refresh waited for both.
:class:`PriorityLane` keeps the same one-worker contract and serves the
waiting work by priority first and arrival second: a trading job submitted
with :data:`PRIORITY_TRADING` starts as soon as the work running now ends.
Work that is already running is never interrupted.

The worker is a one-thread ``ThreadPoolExecutor``: every submit hands it one
"run the next item" call, and the call picks the best waiting item. So the
lane keeps the pool's rules at exit: a process that ends waits for the work
in hand, which a daemon thread would cut off half way.
"""

from __future__ import annotations

import heapq
import itertools
import threading
from collections.abc import Callable
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from typing import Any

#: Trading work (the scheduled price ingest, the tick): served first.
PRIORITY_TRADING = 0
#: Everything else, in arrival order.
PRIORITY_NORMAL = 1


class PriorityLane(Executor):
    """One worker thread, its waiting work ordered by priority then arrival."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._heap: list[tuple[int, int, Future[Any], Callable[..., Any], tuple, dict]] = []
        self._seq = itertools.count()
        self._guard = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"stonks-job-{name}")

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        return self.submit_at(PRIORITY_NORMAL, fn, *args, **kwargs)

    def submit_at(
        self, priority: int, fn: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Future[Any]:
        """Queue ``fn``; lower ``priority`` values start first."""
        future: Future[Any] = Future()
        with self._guard:
            # Raises RuntimeError after shutdown, before anything is queued.
            # The worker cannot pick the item early: it needs the guard.
            self._pool.submit(self._run_next)
            heapq.heappush(self._heap, (priority, next(self._seq), future, fn, args, kwargs))
        return future

    def _run_next(self) -> None:
        with self._guard:
            if not self._heap:
                return
            _priority, _seq, future, fn, args, kwargs = heapq.heappop(self._heap)
        if not future.set_running_or_notify_cancel():
            return
        try:
            result = fn(*args, **kwargs)
        except BaseException as exc:
            future.set_exception(exc)
        else:
            future.set_result(result)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        with self._guard:
            waiting = [item[2] for item in self._heap] if cancel_futures else []
            if cancel_futures:
                self._heap.clear()
            # Inside the guard, so no submit slips in between.
            self._pool.shutdown(wait=False, cancel_futures=cancel_futures)
        for future in waiting:  # outside: a done callback may take other locks
            future.cancel()
        if wait:
            self._pool.shutdown(wait=True)
