"""The executors of the job runner: a lane that serves trading work first
(REQ-OPS-SCHED-20) and the general pool (:class:`GeneralPool`), whose worker
can be lent out while its job only waits for another one.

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
from collections import deque
from collections.abc import Callable
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from typing import Any

#: Trading work (the scheduled price ingest, the tick): served first.
PRIORITY_TRADING = 0
#: Everything else, in arrival order.
PRIORITY_NORMAL = 1


#: Threads the general pool may hold beside its workers, for jobs that lent
#: their worker out and wait. They only sleep.
_MOST_LENT = 256


class GeneralPool(Executor):
    """At most ``workers`` items at once, in arrival order.

    A thread whose job only waits for another job calls :meth:`give_back`, so
    the next item can start, and :meth:`take` before it goes on with real
    work. A thread that comes back goes before items that have not started."""

    def __init__(self, workers: int) -> None:
        if workers < 1:
            raise ValueError("workers must be >= 1")
        self._workers = workers
        self._busy = 0
        self._returning = 0
        self._waiting: deque[tuple[Future[Any], Callable[..., Any], tuple, dict]] = deque()
        self._change = threading.Condition()
        self._thread = threading.local()
        self._closed = False
        self._pool = ThreadPoolExecutor(
            max_workers=workers + _MOST_LENT, thread_name_prefix="stonks-job"
        )

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        future: Future[Any] = Future()
        with self._change:
            if self._closed:
                raise RuntimeError("cannot schedule new futures after shutdown")
            self._waiting.append((future, fn, args, kwargs))
            self._start_next()
        return future

    def _start_next(self) -> None:
        """Start what fits (called with ``_change`` held)."""
        while self._waiting and self._busy + self._returning < self._workers:
            self._busy += 1
            self._pool.submit(self._run, *self._waiting.popleft())
        self._change.notify_all()

    def _run(self, future: Future[Any], fn: Callable[..., Any], args: tuple, kwargs: dict) -> None:
        self._thread.holds = True
        try:
            if not future.set_running_or_notify_cancel():
                return
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:
                future.set_exception(exc)
            else:
                future.set_result(result)
        finally:
            if self._thread.holds:
                self._thread.holds = False
                self._free()

    def _free(self) -> None:
        with self._change:
            self._busy -= 1
            self._start_next()

    def give_back(self) -> bool:
        """This thread's worker is free for other items. False (and nothing
        changes) when the caller holds none of this pool."""
        if not getattr(self._thread, "holds", False):
            return False
        self._thread.holds = False
        self._free()
        return True

    def take(self, timeout: float) -> bool:
        """A worker for this thread again, once one is free. False when none
        was within ``timeout`` seconds."""
        with self._change:
            self._returning += 1
            try:
                if not self._change.wait_for(lambda: self._busy < self._workers, timeout):
                    return False
                self._busy += 1
                self._thread.holds = True
                return True
            finally:
                self._returning -= 1
                self._start_next()

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        """Take nothing new. Without ``cancel_futures`` this waits until the
        waiting items have started."""
        with self._change:
            self._closed = True
            dropped = [item[0] for item in self._waiting] if cancel_futures else []
            if cancel_futures:
                self._waiting.clear()
            self._change.wait_for(lambda: not self._waiting)
            self._pool.shutdown(wait=False)
        for future in dropped:  # outside: a done callback may take other locks
            future.cancel()
        if wait:
            self._pool.shutdown(wait=True)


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
