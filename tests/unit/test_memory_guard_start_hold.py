"""A research job waits in the queue while memory is short (REQ-LEAD-RANK-20).

The memory guard stops running research jobs once the app's memory outside
the DuckDB cache passes the limit. Starting a new heavy job (a ranking model
fit, a lab run) at that moment only gets it stopped, so the job runner holds
queued research jobs back while the guard says memory is short, and starts
them once it is not. Ticks, ingests and backups are never held."""

from __future__ import annotations

import threading
import time

from stonks.app.jobs import JobRunner, JobStore
from stonks.app.memory_guard import RESET_FRACTION, MemoryGuard
from stonks.store.state import SqliteState

GB = 2**30
LIMIT = 10 * GB


class _NoJobs:
    def abort_research(self, reason, *, started_after=None):
        return []


def _guard(reading: list[int]) -> MemoryGuard:
    return MemoryGuard(
        _NoJobs(),  # type: ignore[arg-type]
        limit=lambda: LIMIT,
        probe=lambda: reading[0],
        collect=lambda: None,
    )


def test_the_guard_does_not_hold_starts_before_it_has_read_memory():
    assert not _guard([0]).holds_starts()


def test_memory_near_the_limit_holds_starts_and_freed_memory_lets_them_go():
    reading = [int(LIMIT * (RESET_FRACTION + 0.05))]
    guard = _guard(reading)
    guard.check()
    assert guard.holds_starts()
    reading[0] = int(LIMIT * (RESET_FRACTION - 0.05))
    guard.check()
    assert not guard.holds_starts()


def test_a_trip_holds_starts_until_memory_falls_below_the_reset_level():
    reading = [LIMIT + GB]
    guard = _guard(reading)
    guard.check()
    assert guard.tripped
    assert guard.holds_starts()
    reading[0] = int(LIMIT * (RESET_FRACTION - 0.01))
    guard.check()
    assert not guard.tripped
    assert not guard.holds_starts()


def test_without_a_limit_nothing_is_held():
    guard = MemoryGuard(_NoJobs(), limit=lambda: None, probe=lambda: 99 * GB)  # type: ignore[arg-type]
    guard.check()
    assert not guard.holds_starts()


class _FakeGuard:
    def __init__(self) -> None:
        self.short = threading.Event()
        self.short.set()

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def holds_starts(self) -> bool:
        return self.short.is_set()


def _store(tmp_path) -> JobStore:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    return JobStore(path)


def test_the_runner_holds_a_research_job_while_memory_is_short(tmp_path):
    store = _store(tmp_path)
    runner = JobRunner(store, max_workers=2, retry_delays=())
    runner.gate_retry_seconds = 0.05
    guard = _FakeGuard()
    runner.watch_memory(guard)
    runner.register("fit", lambda params, ctx: {"ok": True}, cancellable=True)
    runner.register("tick", lambda params, ctx: {"ok": True}, lock="lake_write")
    try:
        fit = runner.submit("fit", {})
        tick = runner.submit("tick", {})
        # an operator job is never held back
        assert runner.wait(tick.id, timeout=5).status == "succeeded"
        time.sleep(0.2)
        assert store.get(fit.id).status == "queued"
        guard.short.clear()
        assert runner.wait(fit.id, timeout=5).status == "succeeded"
    finally:
        runner.shutdown()


def test_a_broken_memory_reading_never_blocks_work(tmp_path):
    class Broken(_FakeGuard):
        def holds_starts(self) -> bool:
            raise RuntimeError("no reading")

    store = _store(tmp_path)
    runner = JobRunner(store, max_workers=1, retry_delays=())
    runner.gate_retry_seconds = 0.05
    runner.watch_memory(Broken())
    runner.register("fit", lambda params, ctx: {"ok": True}, cancellable=True)
    try:
        job = runner.submit("fit", {})
        assert runner.wait(job.id, timeout=5).status == "succeeded"
    finally:
        runner.shutdown()


def test_a_job_held_for_memory_can_still_be_cancelled(tmp_path):
    store = _store(tmp_path)
    runner = JobRunner(store, max_workers=1, retry_delays=())
    runner.gate_retry_seconds = 0.05
    runner.watch_memory(_FakeGuard())
    ran = []
    runner.register("fit", lambda params, ctx: ran.append(1), cancellable=True)
    try:
        job = runner.submit("fit", {})
        time.sleep(0.1)
        assert runner.cancel(job.id).status == "cancelled"
        time.sleep(0.3)
        assert not runner.is_tracked(job.id)
        assert not ran
    finally:
        runner.shutdown()
