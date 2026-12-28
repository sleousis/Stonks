"""The heartbeat of a trial ledger run.

The reaper (:meth:`~stonks.lab.trials.TrialLedger.reap_unfinished`) closes
every run without a verdict whose last sign of life is older than the
offload lease, and a verdict freezes the row (REQ-LAB-LEDG-9). So whatever
writes a run (the lab runner, an options backtest) keeps it alive with
:func:`keep_alive` until it has its verdict.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from stonks.lab.trials import TrialLedger
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.lab.run_heartbeat")


@contextmanager
def keep_alive(path: Path, run_id: str, lease_seconds: float) -> Iterator[None]:
    """Touch ``run_id``'s ledger row in the state file ``path`` every
    quarter lease while the block runs, on a thread with its own
    connection, so the reaper never closes a run that is still going."""
    stop = threading.Event()
    beat = _Heartbeat(path, run_id, lease_seconds / 4, stop)
    beat.start()
    try:
        yield
    finally:
        stop.set()
        beat.join(timeout=5)


class _Heartbeat(threading.Thread):
    """Touches a lab run's ledger row every ``interval`` seconds until
    ``stop`` is set (a daemon thread with its own SQLite connection)."""

    def __init__(self, path: Path, run_id: str, interval: float, stop: threading.Event) -> None:
        super().__init__(name=f"lab-heartbeat-{run_id}", daemon=True)
        self._path, self._run_id, self._interval, self._halt = path, run_id, interval, stop

    def run(self) -> None:
        while not self._halt.wait(self._interval):
            try:
                with SqliteState(self._path) as state:
                    TrialLedger(state, self._path.parent).touch(self._run_id)
            except Exception as exc:  # a missed beat only risks a later reap
                _log.warning("lab.heartbeat.failed", run_id=self._run_id, error=str(exc))
