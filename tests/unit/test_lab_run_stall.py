"""The lab run that never finished (2026-12-06, P49).

An ``investments_swing`` run on ``["SPY.US"]`` sat in its out-of-sample test
for good: the strategy's empty ``universe`` param made it list every ticker
with daily bars in the live lake (``lake.bar_tickers``), a scan of 327,000
Parquet series that the backfill kept growing, while tuning on a worker
snapshot of the run's own tickers took a minute. These tests pin the fix:
a lab backtest lists only the run's data tickers (the same names a worker
snapshot holds, RS-01), the scoped read never touches the whole store, and
a cancel interrupts a running lake query.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta

import duckdb
import pandas as pd
import pytest

from stonks.app.jobs import JobContext, JobRunner, JobStore
from stonks.backtest.engine import BacktestConfig
from stonks.core.interval import Interval
from stonks.lab.backtesting import backtest_config, run_backtest
from stonks.lab.dataset import LabDataset
from stonks.lab.survival.oos import OutOfSampleTest
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.store.state import SqliteState
from stonks.strategies.examples import investments_swing as swing_module
from stonks.strategies.examples.investments_swing import InvestmentsSwing
from tests.unit.trend_helpers import DATES, build_lake, trend

UNIVERSE = ["AAA.US", "BBB.US"]
#: Names in the lake that are not part of the run.
OTHERS = ["ZZ1.US", "ZZ2.US", "ZZ3.US"]


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    series = {t: trend(0.001 * (i + 1), seed=i) for i, t in enumerate(UNIVERSE + OTHERS)}
    series["SPY.US"] = trend(0.0005, seed=40)
    series["VIX.INDX"] = 15.0 + trend(0.0, seed=41, vol=0.001)
    db = build_lake(tmp_path_factory.mktemp("lab_stall") / "lake.duckdb", series)
    yield db
    db.close()


def _dataset(lake: DuckDBLake, universe: list[str] | None = None) -> LabDataset:
    return LabDataset(
        lake=lake,
        universe=list(UNIVERSE if universe is None else universe),
        start=DATES[400].date(),
        end=DATES[-1].date(),
        train_ratio=0.6,
        benchmark="none",
    )


# ---- the store -------------------------------------------------------------------


def test_bar_first_stamps_reads_only_the_named_tickers(lake):
    every = lake.bar_first_stamps(Interval.DAY_1)
    scoped = lake.bar_first_stamps(Interval.DAY_1, tickers=["AAA.US", "NOPE.US"])
    assert set(scoped) == {"AAA.US"}
    assert scoped["AAA.US"] == every["AAA.US"]
    assert lake.bar_first_stamps(Interval.DAY_1, tickers=[]) == {}


def test_bar_first_stamps_reads_the_series_index_on_a_parquet_lake(tmp_path, monkeypatch):
    lake = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lake.migrate()
    try:
        days = pd.bdate_range("2024-01-02", periods=5)
        for i, t in enumerate(["AAA.US", "BBB.US"]):
            lake.upsert_bars(
                pd.DataFrame(
                    {
                        "ticker": t,
                        "timestamp": days[i:],
                        "open": 1.0,
                        "high": 1.0,
                        "low": 1.0,
                        "close": 1.0,
                        "adj_close": 1.0,
                        "volume": 1.0,
                    }
                ),
                Interval.DAY_1,
            )
        assert lake.bar_series_ready()
        expected = {"AAA.US": days[0].to_pydatetime(), "BBB.US": days[1].to_pydatetime()}

        def no_store_scan(query, params=None):
            raise AssertionError(f"scanned the bar store: {query}")

        # every whole-store read would go through the ``bars`` view (lake.sql)
        monkeypatch.setattr(lake, "sql", no_store_scan)
        assert lake.bar_first_stamps(Interval.DAY_1) == expected
        assert lake.bar_first_stamps(Interval.DAY_1, tickers=["BBB.US"]) == {
            "BBB.US": expected["BBB.US"]
        }
    finally:
        lake.close()


def test_a_scoped_session_lists_only_its_tickers(lake):
    view = PitSession(lake, listed=("AAA.US", "ZZ1.US")).at(datetime(2030, 1, 1))
    assert view.bar_tickers(Interval.DAY_1) == ["AAA.US", "ZZ1.US"]
    unscoped = PitSession(lake).at(datetime(2030, 1, 1)).bar_tickers(Interval.DAY_1)
    assert set(unscoped) >= set(UNIVERSE + OTHERS)


# ---- the lab ---------------------------------------------------------------------


def test_a_lab_backtest_lists_the_runs_data_tickers(lake):
    dataset = _dataset(lake).for_strategy(InvestmentsSwing({}))
    config = backtest_config(dataset, dataset.val_window)
    assert isinstance(config, BacktestConfig)
    assert config.listed_tickers is not None
    # the universe plus the strategy's references (SPY, VIX, sector ETFs),
    # never the other names in the lake
    assert {*UNIVERSE, "SPY.US", "VIX.INDX"} <= set(config.listed_tickers)
    assert not set(config.listed_tickers) & set(OTHERS)
    # a dataset with no members (resolved later from a stored universe)
    # does not narrow the lake
    assert backtest_config(_dataset(lake, []), dataset.val_window).listed_tickers is None


def test_a_strategy_in_a_lab_backtest_never_sees_tickers_outside_the_run(lake, monkeypatch):
    seen: list[list[str]] = []
    real = swing_module.lake_universe

    def spy(lake_view, classes):
        got = real(lake_view, classes)
        seen.append(got)
        return got

    monkeypatch.setattr(swing_module, "lake_universe", spy)
    dataset = _dataset(lake).for_strategy(InvestmentsSwing({}))
    run_backtest(InvestmentsSwing({}), dataset, dataset.val_window)
    assert seen, "the strategy never asked for its universe"
    # the run's own names (its universe and references), never the rest
    assert all(not set(names) & set(OTHERS) for names in seen)


def test_the_out_of_sample_test_no_longer_waits_on_a_whole_store_scan(lake, monkeypatch):
    """The hang itself: a whole-store ``bar_first_stamps`` that never ends
    (the 327,000-series scan) must not be on the out-of-sample test's path."""
    release = threading.Event()
    real = DuckDBLake.bar_first_stamps

    def whole_store_blocks(self, interval, tickers=None):
        if tickers is None:  # the scan of every series in the store
            release.wait(30)
            raise AssertionError("the lab read every bar series in the lake")
        return real(self, interval, tickers=tickers)

    monkeypatch.setattr(DuckDBLake, "bar_first_stamps", whole_store_blocks)
    strategy = InvestmentsSwing({})
    dataset = _dataset(lake, ["SPY.US"]).for_strategy(strategy)
    outcome: dict[str, object] = {}

    def run() -> None:
        try:
            outcome["report"] = OutOfSampleTest().run(strategy, dataset)
        except BaseException as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    started = time.monotonic()
    worker.start()
    worker.join(25)
    release.set()
    worker.join(10)
    assert not worker.is_alive()
    assert "error" not in outcome, outcome.get("error")
    assert outcome["report"] is not None
    assert time.monotonic() - started < 25


# ---- cancel frees the worker -----------------------------------------------------


def test_interrupt_stops_a_running_lake_query(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    errors: list[BaseException] = []

    def long_query() -> None:
        try:
            lake.sql("SELECT COUNT(*) FROM range(100000000000) a")
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=long_query, daemon=True)
    worker.start()
    time.sleep(0.5)
    assert worker.is_alive()
    lake.interrupt()
    worker.join(15)
    try:
        assert not worker.is_alive()
        assert errors and isinstance(errors[0], duckdb.InterruptException)
    finally:
        lake.close()


def test_interrupt_on_a_closed_lake_is_harmless(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.close()
    lake.interrupt()


# ---- the job: cancel interrupts, a stall is marked --------------------------------


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    return JobStore(path)


def _wait(runner: JobRunner, job_id: str):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = runner.store.get(job_id)
        if job.is_terminal:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def test_a_cancel_interrupts_the_lake_query_a_lab_job_is_in(store, tmp_path):
    """The stuck run's thread sat in one DuckDB query that no checkpoint
    could reach: a cancel must stop the query and free the worker."""
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    in_query = threading.Event()

    def handler(params, ctx):
        with ctx.interrupting(lake.interrupt), ctx.step("oos", "Out-of-sample test"):
            in_query.set()
            lake.sql("SELECT COUNT(*) FROM range(100000000000) a")  # never ends alone
        return {"finished": True}

    runner = JobRunner(store, max_workers=1)
    runner.register("lab", handler, cancellable=True)
    try:
        job = runner.submit("lab", {})
        assert in_query.wait(10)
        time.sleep(0.3)  # inside the query
        started = time.monotonic()
        runner.cancel(job.id)
        done = _wait(runner, job.id)
        assert time.monotonic() - started < 10
    finally:
        runner.shutdown()
        lake.close()
    assert done.status == "cancelled"
    assert done.error == "cancelled while running"


def test_interrupting_runs_at_once_when_the_cancel_came_first(store):
    calls: list[str] = []
    ctx = JobContext(job_id="j", _store=store)
    ctx.request_cancel()
    with ctx.interrupting(lambda: calls.append("stop")):
        pass
    assert calls == ["stop"]
    ctx.request_cancel()  # the block ended: no longer called
    assert calls == ["stop"]


def test_a_failing_interrupt_does_not_break_the_cancel(store):
    ctx = JobContext(job_id="j", _store=store)

    def broken() -> None:
        raise RuntimeError("closed")

    with ctx.interrupting(broken):
        ctx.request_cancel()
    assert ctx.cancel_requested


def test_an_error_without_a_cancel_still_fails_the_job(store):
    def handler(params, ctx):
        raise RuntimeError("boom")

    runner = JobRunner(store, max_workers=1)
    runner.register("lab", handler, cancellable=True)
    try:
        done = _wait(runner, runner.submit("lab", {}).id)
    finally:
        runner.shutdown()
    assert done.status == "failed"


def _quiet_running_job(store: JobStore, minutes: float, kind: str = "lab") -> str:
    job = store.create(kind, {})
    assert store.claim(job.id)
    moved = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
    doc = {
        "version": 1,
        "root": {"key": "root", "label": "Lab run", "status": "running"},
        "fraction": 0.54375,
        "eta_seconds": 709.0,
        "active_path": [
            {"key": "survival", "label": "Robustness tests", "status": "running"},
            {"key": "oos", "label": "Out-of-sample test", "status": "running"},
            {
                "key": "simulate",
                "label": "Simulating",
                "status": "running",
                "total": 14,
                "done": 0,
                "unit": "day",
            },
        ],
        "updated_at": moved,
        "alive_at": datetime.now(UTC).isoformat(),
    }
    store.write_progress(job.id, 0.54375, "old message", json.dumps(doc))
    return job.id


def test_a_quiet_cancellable_job_reads_as_stalled_with_its_step(store):
    store.cancellable_kind = lambda kind: kind == "lab"
    store.stall_after_seconds = lambda: 30 * 60.0
    job = store.get(_quiet_running_job(store, minutes=31))
    assert job.stalled_since is not None
    assert job.stalled_step == "Robustness tests: Out-of-sample test, Simulating, 0 of 14 days"
    assert job.eta_seconds is None  # a stale ETA is not shown
    assert job.cancellable


def test_a_job_that_moved_recently_is_not_stalled(store):
    store.cancellable_kind = lambda kind: kind == "lab"
    store.stall_after_seconds = lambda: 30 * 60.0
    job = store.get(_quiet_running_job(store, minutes=5))
    assert job.stalled_since is None and job.stalled_step is None
    assert job.eta_seconds == pytest.approx(709.0)


def test_only_cancellable_jobs_read_as_stalled(store):
    store.cancellable_kind = lambda kind: kind == "lab"
    store.stall_after_seconds = lambda: 60.0
    assert store.get(_quiet_running_job(store, minutes=90, kind="tick")).stalled_since is None


def test_an_unreadable_stall_limit_never_fails_a_read(store):
    store.cancellable_kind = lambda kind: kind == "lab"

    def broken() -> float:
        raise RuntimeError("settings")

    store.stall_after_seconds = broken
    assert store.get(_quiet_running_job(store, minutes=90)).stalled_since is None
