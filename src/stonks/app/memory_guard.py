"""The job memory guard: no research job can take the app down.

On 2026-12-08 two API backtests grew ``stonks serve`` to 103 GB of private
memory and the machine ran out of commit; nothing could stop them but a
forced restart. Jobs run as threads of the app, so their memory cannot be
told apart. The guard samples the whole process instead: when its private
memory passes the limit (``[jobs] memory_limit_gb``, else
``memory_fraction`` of RAM), every running cancellable research job
(backtests, lab runs, sweeps) is stopped at its next checkpoint and ends
``failed`` with a plain sentence. Ticks, ingests and backups are never
touched. The probe is :mod:`stonks.memory` (standard library only).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING

from stonks.logging import get_logger
from stonks.memory import GB, process_private_bytes

if TYPE_CHECKING:
    from stonks.app.jobs import JobRunner

_log = get_logger(__name__)


def memory_message(used: int, limit: int) -> str:
    """The plain error a stopped job shows."""
    return (
        f"stopped: the app's memory reached {used / GB:.1f} GB, over the "
        f"{limit / GB:.1f} GB limit for jobs. Try a smaller universe or a shorter "
        "window, or raise [jobs] memory_limit_gb."
    )


class MemoryGuard:
    """Samples the process memory every ``interval()`` seconds on a daemon
    thread and stops research jobs over ``limit()`` bytes. ``limit`` and
    ``interval`` are read on every sample, so a settings change applies
    without a restart. ``limit()`` or ``probe()`` returning ``None`` skips
    the sample."""

    def __init__(
        self,
        runner: JobRunner,
        *,
        limit: Callable[[], int | None],
        probe: Callable[[], int | None] = process_private_bytes,
        interval: Callable[[], float] = lambda: 5.0,
    ) -> None:
        self._runner = runner
        self._limit = limit
        self._probe = probe
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check(self) -> list[str]:
        """One sample: the ids of the jobs it asked to stop."""
        limit = self._limit()
        if not limit:
            return []
        used = self._probe()
        if used is None or used <= limit:
            return []
        stopped = self._runner.abort_research(memory_message(used, limit))
        if stopped:
            _log.error(
                "jobs.memory_limit",
                used_gb=round(used / GB, 2),
                limit_gb=round(limit / GB, 2),
                stopped=stopped,
            )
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
