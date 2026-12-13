"""Running backtests stop on cancel, and the memory guard stops research
jobs before they take the app down (incident 2026-12-08).

Two API backtests grew the app to 103 GB of private memory. A cancel was
refused ("running and cannot be cancelled"), so only a forced restart
stopped them."""

from __future__ import annotations

import time
from datetime import date
from typing import Any
from unittest.mock import MagicMock

import pytest

from stonks.app.jobs import JobRunner, JobStore
from stonks.app.memory_guard import MemoryGuard
from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.cancel import cancellation, checkpoint
from stonks.core.types import Portfolio
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.unit.trend_helpers import DATES, build_lake, trend


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    return JobStore(path)


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    db = build_lake(
        tmp_path_factory.mktemp("cancel") / "lake.duckdb", {"AAA.US": trend(0.001, seed=1)}
    )
    yield db
    db.close()


def _wait(runner: JobRunner, job_id: str, timeout: float = 20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = runner.store.get(job_id)
        if job.is_terminal:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def _wait_running(runner: JobRunner, job_id: str) -> None:
    deadline = time.monotonic() + 20
    while runner.store.get(job_id).status != "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)


class _Slow(BuyAndHold):
    """Takes a while on every bar, like a strategy on a big lake."""

    def estimate_return(self, ticker: str, as_of: date, lake: Any) -> float | None:
        time.sleep(0.02)
        return super().estimate_return(ticker, as_of, lake)


def _backtest(lake) -> Backtester:
    config = BacktestConfig(
        start=DATES[0].date(), end=DATES[-1].date(), universe=["AAA.US"], listed_tickers=("AAA.US",)
    )
    broker = SimulatedBroker(portfolio=Portfolio(cash=10_000.0, positions={}))
    return Backtester(
        strategies=[_Slow({"ticker": "AAA.US"})], broker=broker, lake=lake, config=config
    )


# ---- the checkpoint --------------------------------------------------------------


def test_a_checkpoint_does_nothing_outside_a_job():
    checkpoint()


def test_the_backtest_loop_checks_for_a_cancel_on_every_bar(lake):
    calls: list[int] = []

    class Stop(Exception):
        pass

    def check() -> None:
        calls.append(1)
        if len(calls) == 5:
            raise Stop

    with cancellation(check), pytest.raises(Stop):
        _backtest(lake).run()
    assert len(calls) == 5


# ---- cancel ----------------------------------------------------------------------


def test_a_running_backtest_job_stops_within_seconds_of_a_cancel(store, lake):
    runner = JobRunner(store, max_workers=1)
    runner.register("backtest", lambda params, ctx: _backtest(lake).run(), cancellable=True)
    try:
        job = runner.submit("backtest", {})
        _wait_running(runner, job.id)
        time.sleep(0.3)
        started = time.monotonic()
        runner.cancel(job.id)
        done = _wait(runner, job.id)
        assert time.monotonic() - started < 5
    finally:
        runner.shutdown()
    assert done.status == "cancelled"


def test_backtest_and_sweep_jobs_are_registered_cancellable(store):
    from stonks.app.lab import BACKTEST_JOB, LAB_SWEEP_JOB, LabService

    runner = JobRunner(store, max_workers=1)
    try:
        LabService(MagicMock(), MagicMock(), runner)
        assert runner.store.cancellable_kind is not None
        assert runner.store.cancellable_kind(BACKTEST_JOB)
        assert runner.store.cancellable_kind(LAB_SWEEP_JOB)
    finally:
        runner.shutdown()


# ---- the memory guard ------------------------------------------------------------


def test_the_guard_fails_running_research_jobs_over_the_limit(store, lake):
    runner = JobRunner(store, max_workers=2)
    runner.register("backtest", lambda params, ctx: _backtest(lake).run(), cancellable=True)
    reading = {"bytes": 1 * 2**30}
    guard = MemoryGuard(runner, limit=lambda: 4 * 2**30, probe=lambda: reading["bytes"])
    try:
        job = runner.submit("backtest", {})
        _wait_running(runner, job.id)
        assert guard.check() == []  # under the limit: nothing happens
        reading["bytes"] = 5 * 2**30
        assert guard.check() == [job.id]
        done = _wait(runner, job.id)
    finally:
        runner.shutdown()
    assert done.status == "failed"
    assert done.error is not None
    assert "memory" in done.error
    assert "5.0 GB" in done.error and "4.0 GB" in done.error


def test_the_guard_leaves_operator_jobs_alone(store):
    runner = JobRunner(store, max_workers=1)
    release = {"go": False}

    def tick(params, ctx):
        while not release["go"]:
            checkpoint()
            time.sleep(0.02)
        return {"ok": True}

    runner.register("tick", tick, lock="ticks", restart="wait")
    guard = MemoryGuard(runner, limit=lambda: 1, probe=lambda: 2**30)
    try:
        job = runner.submit("tick", {})
        _wait_running(runner, job.id)
        assert guard.check() == []
        release["go"] = True
        done = _wait(runner, job.id)
    finally:
        runner.shutdown()
    assert done.status == "succeeded"


def test_the_guard_is_off_without_a_limit_or_a_reading(store):
    runner = JobRunner(store, max_workers=1)
    try:
        assert MemoryGuard(runner, limit=lambda: None, probe=lambda: 2**40).check() == []
        assert MemoryGuard(runner, limit=lambda: 1, probe=lambda: None).check() == []
    finally:
        runner.shutdown()


def test_the_guard_thread_samples_until_stopped(store):
    runner = JobRunner(store, max_workers=1)
    samples: list[int] = []

    def probe() -> int:
        samples.append(1)
        return 1

    guard = MemoryGuard(runner, limit=lambda: 2**30, probe=probe, interval=lambda: 0.01)
    guard.start()
    try:
        deadline = time.monotonic() + 5
        while len(samples) < 3:
            assert time.monotonic() < deadline
            time.sleep(0.01)
    finally:
        guard.stop()
        runner.shutdown()
    count = len(samples)
    time.sleep(0.05)
    assert len(samples) == count


def test_a_drain_that_interrupts_a_lake_query_parks_the_job(store):
    """A park for a restart cancels a cancellable ``wait`` job, which
    interrupts the lake query it is in. The interrupted call raises a plain
    error: the job must go back to queued, not end cancelled."""
    runner = JobRunner(store, max_workers=1)
    interrupted = {"flag": False}

    def handler(params, ctx):
        def interrupt() -> None:
            interrupted["flag"] = True

        with ctx.interrupting(interrupt):
            while not interrupted["flag"]:
                time.sleep(0.01)
            raise RuntimeError("INTERRUPT Error: Interrupted!")  # what DuckDB raises

    runner.register("backtest", handler, cancellable=True, restart="wait")
    try:
        job = runner.submit("backtest", {})
        _wait_running(runner, job.id)
        runner.hold()  # as the drain does: without it a parked job starts again
        assert runner.request_park(long_jobs="checkpoint") == [job.id]
        deadline = time.monotonic() + 10
        while runner.store.get(job.id).status == "running":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        parked = runner.store.get(job.id)
    finally:
        runner.shutdown(keep_queued=True)
    assert parked.status == "queued"
