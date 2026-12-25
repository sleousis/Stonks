"""The job memory guard: no research job can take the app down.

On 2026-12-08 two API backtests grew ``stonks serve`` to 103 GB of private
memory and the machine ran out of commit; nothing could stop them but a
forced restart. Jobs run as threads of the app, so their memory cannot be
told apart. The guard samples the whole app instead: when the private memory
of the process outside DuckDB's cache, plus that of its worker processes,
passes the limit (``[jobs] memory_limit_gb``, else
``memory_fraction`` of RAM), every running cancellable research job
(backtests, lab runs, sweeps) is stopped at its next checkpoint and ends
``failed`` with a plain sentence. Ticks, ingests and backups are never
touched.

What it measures. The app's private bytes (:mod:`stonks.memory`) minus the
memory DuckDB reports it holds (:func:`stonks.store.duck.duckdb_held_bytes`),
plus the private bytes of the worker processes it started. Tuning and the
robustness tests run in those (``lab/parallel.py``), so without them a run
could fill the machine unseen. A worker's own DuckDB cache counts too: the
app cannot ask it for that number, and it is memory all the same.
DuckDB keeps the blocks it reads cached up to its own ``memory_limit``
(80 percent of RAM by default), so on 2026-12-09 the lake's cache alone
passed the guard's limit and every new job was stopped. DuckDB is capped by
its limit, a job's Python heap is not, so the guard watches the heap. When
DuckDB cannot be read the guard counts all private bytes, as before.

Hysteresis. Freed memory does not always go back to the system at once,
so after an abort the process can stay over the limit for a while. The
guard therefore:

* collects garbage and measures again before it stops anything;
* trips once: it logs and notifies admins once per trip, not per sample;
* stays tripped until memory falls below :data:`RESET_FRACTION` of the
  limit, and only a rise over the limit after that is a fresh trip;
* while tripped, stops only jobs that started after the last trip, and
  only when memory grew past the trip reading (by :data:`GROWTH_FRACTION`
  of the limit). A job that started after the trip while memory holds
  still is never stopped.
"""

from __future__ import annotations

import gc
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from stonks.logging import get_logger
from stonks.memory import GB, process_private_bytes, worker_private_bytes
from stonks.store.duck import duckdb_held_bytes

if TYPE_CHECKING:
    from stonks.app.jobs import JobRunner

_log = get_logger(__name__)

#: Below this share of the limit the guard is armed again after a trip.
RESET_FRACTION = 0.85
#: While tripped, memory must grow this share of the limit past the trip
#: reading before jobs newer than the trip are stopped (sampling noise).
GROWTH_FRACTION = 0.02


def job_memory_bytes(
    *,
    private: Callable[[], int | None] = process_private_bytes,
    duckdb: Callable[[], int | None] = duckdb_held_bytes,
    workers: Callable[[], int] = worker_private_bytes,
) -> int | None:
    """The memory the guard compares with its limit: private bytes minus
    what DuckDB holds, never below zero, plus the worker processes. ``None``
    when private bytes are unknown. A DuckDB or worker reading that fails
    counts zero."""
    used = private()
    if used is None:
        return None
    try:
        held = duckdb() or 0
    except Exception as exc:  # a failed reading keeps the whole process
        _log.warning("jobs.memory_guard_duckdb_failed", error=str(exc))
        held = 0
    try:
        spread = workers()
    except Exception as exc:  # the app's own reading still counts
        _log.warning("jobs.memory_guard_workers_failed", error=str(exc))
        spread = 0
    return max(0, used - int(held)) + spread


def memory_message(used: int, limit: int) -> str:
    """The plain error a stopped job shows."""
    return (
        f"stopped: the app's memory outside the DuckDB cache reached {used / GB:.1f} GB, "
        f"over the {limit / GB:.1f} GB limit for jobs. Try a smaller universe or a shorter "
        "window, or raise [jobs] memory_limit_gb."
    )


def notice_text(used: int, limit: int, stopped: list[str]) -> str:
    """The plain admin notice for one trip."""
    count = len(stopped)
    jobs = (
        "no research job was running"
        if not count
        else (f"{count} research job{'s' if count != 1 else ''} stopped")
    )
    return (
        f"The app's memory outside the DuckDB cache reached {used / GB:.1f} GB, "
        f"over the {limit / GB:.1f} GB limit for jobs: {jobs}."
    )


def _utcnow() -> datetime:
    return datetime.now(UTC)


class MemoryGuard:
    """Samples the app's memory outside DuckDB (:func:`job_memory_bytes`)
    every ``interval()`` seconds on a daemon thread and stops research jobs
    over ``limit()`` bytes. ``limit`` and ``interval`` are read on every sample, so a settings change applies
    without a restart. ``limit()`` or ``probe()`` returning ``None`` skips
    the sample. ``collect`` frees garbage before a stop (``gc.collect``),
    ``now`` is the wall clock job start times compare with, and ``notify``
    gets one plain sentence per trip (a failure is logged, never raised)."""

    def __init__(
        self,
        runner: JobRunner,
        *,
        limit: Callable[[], int | None],
        probe: Callable[[], int | None] = job_memory_bytes,
        interval: Callable[[], float] = lambda: 5.0,
        collect: Callable[[], object] = gc.collect,
        now: Callable[[], datetime] = _utcnow,
        notify: Callable[[str], None] | None = None,
    ) -> None:
        self._runner = runner
        self._limit = limit
        self._probe = probe
        self._interval = interval
        self._collect = collect
        self._now = now
        self._notify = notify
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: When the last trip happened and what memory read then; ``None``
        #: while armed.
        self._tripped_at: datetime | None = None
        self._trip_used = 0
        #: Whether the last sample read memory short (over
        #: :data:`RESET_FRACTION` of the limit); new research jobs wait then.
        self._short = False

    @property
    def tripped(self) -> bool:
        return self._tripped_at is not None

    def holds_starts(self) -> bool:
        """Whether a queued research job should wait before it starts: the
        last sample read memory over :data:`RESET_FRACTION` of the limit, or
        the guard tripped and memory has not fallen back yet. A job started
        then would only be stopped (REQ-LEAD-RANK-20)."""
        return self._short or self._tripped_at is not None

    def check(self) -> list[str]:
        """One sample: the ids of the jobs it asked to stop."""
        limit = self._limit()
        if not limit:
            self._short = False
            return []
        used = self._probe()
        if used is None:
            self._short = False
            return []
        self._short = used > limit * RESET_FRACTION
        if self._tripped_at is not None and used < limit * RESET_FRACTION:
            _log.info("jobs.memory_guard_rearmed", used_gb=round(used / GB, 2))
            self._tripped_at = None
        if used <= limit:
            return []
        if self._tripped_at is not None and used <= self._trip_used + limit * GROWTH_FRACTION:
            return []  # still the last trip: nothing new is growing
        used = self._measure_after_collect(used)
        if used is None or used <= limit:
            return []
        if self._tripped_at is None:
            return self._trip(used, limit, started_after=None, always_report=True)
        if used <= self._trip_used + limit * GROWTH_FRACTION:
            return []
        return self._trip(used, limit, started_after=self._tripped_at, always_report=False)

    def _measure_after_collect(self, used: int) -> int | None:
        try:
            self._collect()
        except Exception as exc:  # a failed collect keeps the first reading
            _log.warning("jobs.memory_guard_collect_failed", error=str(exc))
            return used
        return self._probe()

    def _trip(
        self, used: int, limit: int, *, started_after: datetime | None, always_report: bool
    ) -> list[str]:
        at = self._now()
        stopped = self._runner.abort_research(
            memory_message(used, limit), started_after=started_after
        )
        if not stopped and not always_report:
            return []  # growth with nothing newer to stop is not a new trip
        self._tripped_at, self._trip_used = at, used
        _log.error(
            "jobs.memory_limit",
            used_gb=round(used / GB, 2),
            limit_gb=round(limit / GB, 2),
            stopped=stopped,
            newer_than=started_after.isoformat() if started_after else None,
        )
        if self._notify is not None:
            try:
                self._notify(notice_text(used, limit, stopped))
            except Exception as exc:  # a notice never breaks the guard
                _log.warning("jobs.memory_notice_failed", error=str(exc))
        return stopped

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="stonks-memory-guard", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception as exc:  # the guard never takes the app down
                _log.warning("jobs.memory_guard_failed", error=str(exc))
            try:
                wait = max(0.01, float(self._interval()))
            except Exception:
                wait = 5.0
            self._stop.wait(wait)
