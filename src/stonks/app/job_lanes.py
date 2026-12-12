"""A job lane that serves trading work first (REQ-OPS-SCHED-20).

Each lock name of the :class:`~stonks.app.jobs.JobRunner` (``lake_write``,
``tick``) runs its work one item at a time on one worker thread. A plain
``ThreadPoolExecutor`` serves that work in arrival order, so a trading
ingest queued behind a lab ensure or a universe refresh waited for both.
:class:`PriorityLane` keeps the same one-worker contract and serves the
waiting work by priority first and arrival second: a trading job submitted
with :data:`PRIORITY_TRADING` starts as soon as the work running now ends.
Work that is already running is never interrupted.
"""

from __future__ import annotations

import heapq
import itertools
import threading
from collections.abc import Callable
from concurrent.futures import Executor, Future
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
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self._closed = False

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        return self.submit_at(PRIORITY_NORMAL, fn, *args, **kwargs)

    def submit_at(
        self, priority: int, fn: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Future[Any]:
        """Queue ``fn``; lower ``priority`` values start first."""
        future: Future[Any] = Future()
        with self._cond:
            if self._closed:
                raise RuntimeError(f"cannot schedule new work on lane {self.name!r} after shutdown")
            heapq.heappush(self._heap, (priority, next(self._seq), future, fn, args, kwargs))
            if self._thread is None:
                # A daemon, like the runner's other workers it is stopped by
                # shutdown(); it never keeps a finished process alive.
                self._thread = threading.Thread(
                    target=self._work, name=f"stonks-job-{self.name}", daemon=True
                )
                self._thread.start()
            self._cond.notify()
        return future

    def _work(self) -> None:
        while True:
            with self._cond:
                while not self._heap and not self._closed:
                    self._cond.wait()
                if not self._heap:
                    return
                _p, _s, future, fn, args, kwargs = heapq.heappop(self._heap)
            if not future.set_running_or_notify_cancel():
                continue
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:
                future.set_exception(exc)
            else:
                future.set_result(result)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        with self._cond:
            self._closed = True
            if cancel_futures:
                for item in self._heap:
                    item[2].cancel()
                self._heap.clear()
            self._cond.notify_all()
            thread = self._thread
        if wait and thread is not None and thread is not threading.current_thread():
            thread.join()
