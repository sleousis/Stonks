"""Data jobs under a restart (REQ-OPS-CD-48): each finishes the ticker in
hand, records what is done and left, parks, and goes on with the rest only.
Lab-type jobs keep their finished trials (REQ-OPS-CD-49)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import date
from typing import Any

import pytest

from stonks.app.calendars import CalendarRefreshRequest
from stonks.app.drain import wait_until
from stonks.app.ingest import IngestRequest
from stonks.app.lab import LAB_ENSURE_JOB, LabRunRequest
from stonks.app.services import Services
from stonks.app.strategies import StrategyRef
from stonks.app.sweep import SweepRequest
from stonks.app.universes import EnsureDataRequest, UniverseCreate
from stonks.store.state import SqliteState
from tests.fixtures.calendars import FakeCalendarSource
from tests.integration.app.conftest import FakeDataSource, make_fake_source
from tests.integration.app.test_drain import (
    WAIT,
    BlockingSource,
    _crash_records,
    _drained,
    _exit_and_restart,
    _fresh,
    _request,
)

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
BUY_AND_HOLD = "stonks.strategies.examples.buy_and_hold:BuyAndHold"
TICKERS = ["AAA.US", "BBB.US", "CCC.US"]

pytestmark = pytest.mark.usefixtures("no_trading_due")


def _park(svc: Services, go_on: Callable[[], Any], **extra: Any) -> None:
    """Start the drain, let the work in hand finish, wait until drained."""
    svc.drain.start(_request(**extra), actor="test")
    go_on()
    assert wait_until(lambda: _drained(svc), WAIT), svc.drain.status()


def _ended(svc: Services, job_id: str) -> Any:
    assert wait_until(lambda: svc.runner.store.get(job_id).is_terminal, WAIT)
    job = svc.runner.store.get(job_id)
    assert job.status == "succeeded", job.error
    return job


def _ingest_runs(svc: Services, kind: str) -> list[tuple[int, int]]:
    with svc.context.lake() as lake:
        rows = lake.sql(
            "SELECT tickers_ok, tickers_failed FROM ingest_runs WHERE kind = ?"
            " AND finished_at IS NOT NULL ORDER BY id",
            [kind],
        )
    return [(int(a), int(b)) for a, b in rows.itertuples(index=False)]


# ---- ingest, ensure, calendars ----------------------------------------------------------


def test_an_ingest_has_one_run_row_per_part(settings, seeded):
    source = BlockingSource(TICKERS, hold="BBB.US")
    svc = _fresh(settings, source)
    job = svc.ingest.submit(IngestRequest(kind="prices", source="eodhd", tickers=TICKERS))
    assert source.waiting.wait(WAIT)
    _park(svc, source.release.set)
    cursor = svc.runner.store.resume_of(job.id)
    assert cursor["tickers_done"] == ["AAA.US", "BBB.US"]
    assert cursor["tickers_left"] == ["CCC.US"]
    fresh = _exit_and_restart(svc, settings, source)
    try:
        assert _ended(fresh, job.id).result["tickers_ok"] == 3
        assert _ingest_runs(fresh, "prices")[-2:] == [(2, 0), (1, 0)]
        assert source.fetched == TICKERS
    finally:
        fresh.shutdown()
    assert _crash_records(settings) == 0


def test_a_universe_ensure_parks_and_fetches_only_the_tickers_left(settings, seeded):
    source = BlockingSource(TICKERS, hold="AAA.US")
    svc = _fresh(settings, source)
    svc.universes.create(UniverseCreate(id="three", kind="list", spec={"tickers": TICKERS}))
    svc.universes.refresh("three")
    job = svc.universes.submit_ensure(
        "three", EnsureDataRequest(start=date(2026, 4, 1), end=date(2026, 4, 1))
    )
    assert source.waiting.wait(WAIT)
    _park(svc, source.release.set)
    cursor = svc.runner.store.resume_of(job.id)
    assert cursor["tickers_done"] == ["AAA.US"]
    assert cursor["tickers_left"] == ["BBB.US", "CCC.US"]
    fresh = _exit_and_restart(svc, settings, source)
    try:
        report = _ended(fresh, job.id).result
        assert report["tickers_fetched"] == 3
        assert report["tickers_requested"] == 3
        # a ticker left may have been read ahead before the stop, one done never again
        assert source.fetched.count("AAA.US") == 1
    finally:
        fresh.shutdown()
    assert _crash_records(settings) == 0


class _HeldCalendars(FakeCalendarSource):
    def __init__(self) -> None:
        super().__init__()
        self.waiting, self.release = threading.Event(), threading.Event()

    def _check(self, kind: str) -> None:
        self.waiting.set()
        assert self.release.wait(WAIT)
        super()._check(kind)


def test_a_calendar_refresh_parks_between_two_calendars(settings, seeded):
    source = _HeldCalendars()
    svc = _fresh(settings, source)
    request = CalendarRefreshRequest(start=date(2026, 10, 1), end=date(2026, 10, 31))
    job = svc.calendars.submit_refresh(request)
    assert source.waiting.wait(WAIT)
    _park(svc, source.release.set)
    assert svc.runner.store.resume_of(job.id)["tickers_done"] == ["earnings"]
    fresh = _exit_and_restart(svc, settings, source)
    try:
        view = _ended(fresh, job.id).result
        assert (view["status"], view["calendars_ok"], view["calendars_failed"]) == ("ok", 3, 0)
        assert (view["start"], view["end"]) == ("2026-10-01", "2026-10-31")
        assert [c[0] for c in source.calls] == ["earnings", "dividends", "economic"]
        assert _ingest_runs(fresh, "calendars") == [(1, 0), (2, 0)]
    finally:
        fresh.shutdown()


# ---- a lab run and its data job -----------------------------------------------------------


def _lab_request(**extra: Any) -> LabRunRequest:
    base: dict[str, Any] = {
        "strategy": StrategyRef(class_path=MOMENTUM),
        "universe": ["UP.US", "DOWN.US"],
        "start": date(2025, 10, 1),
        "end": date(2026, 4, 1),
        "budget": 6,
        "survival_tests": ["oos"],
        "hypothesis": "Winners keep winning for months",
        "premortem": "Chop",
    }
    return LabRunRequest(**(base | extra))


def test_a_lab_run_parks_with_its_data_job_and_waits_for_the_same_one(settings, seeded):
    source = BlockingSource(["AAA.US", "BBB.US"], hold="AAA.US")
    svc = _fresh(settings, source)
    job = svc.lab.submit_lab_run(_lab_request(universe=["AAA.US", "BBB.US"], ensure_data=True))
    assert source.waiting.wait(WAIT)
    _park(svc, source.release.set)
    parent = svc.runner.store.get(job.id)
    assert parent.status == "queued" and parent.parked
    child = svc.runner.store.resume_of(job.id)["ensure_job_id"]
    assert svc.runner.store.resume_of(child)["tickers_left"] == ["BBB.US"]
    fresh = _exit_and_restart(svc, settings, source)
    try:
        assert wait_until(lambda: fresh.runner.store.get(job.id).is_terminal, WAIT)
        # One bar per ticker is no backtest: what matters is the data job.
        assert "stopped without finishing" not in (fresh.runner.store.get(job.id).error or "")
        assert fresh.runner.store.get(child).status == "succeeded"
        assert source.fetched.count("AAA.US") == 1
        with SqliteState(settings.state.path) as state:
            rows = state.sql("SELECT COUNT(*) FROM jobs WHERE kind = ?", [LAB_ENSURE_JOB])
        assert rows[0][0] == 1
    finally:
        fresh.shutdown()
    assert _crash_records(settings) == 0


class _Gate:
    """Counts backtests of the tuning objective and holds the one at ``at``."""

    def __init__(self, at: int) -> None:
        self.at, self.calls = at, 0
        self.waiting, self.release = threading.Event(), threading.Event()

    def __call__(self) -> None:
        self.calls += 1
        if self.calls == self.at and not self.release.is_set():
            self.waiting.set()
            assert self.release.wait(WAIT)


@pytest.fixture
def serial(settings):
    settings.lab.parallel = settings.lab.parallel.model_copy(update={"max_workers": 1})
    return settings


def _gate_objective(monkeypatch, gate: _Gate) -> None:
    from stonks.lab.objectives import SharpeObjective

    inner = SharpeObjective.evaluate

    def evaluate(self, strategy, dataset):
        gate()
        return inner(self, strategy, dataset)

    monkeypatch.setattr(SharpeObjective, "evaluate", evaluate)


def test_a_lab_run_parks_after_its_trial_and_never_repeats_one(serial, seeded, monkeypatch):
    settings, source = serial, make_fake_source()
    gate = _Gate(at=3)
    _gate_objective(monkeypatch, gate)
    svc = _fresh(settings, source)
    job = svc.lab.submit_lab_run(_lab_request())
    assert gate.waiting.wait(WAIT)
    _park(svc, gate.release.set, long_jobs="checkpoint")
    run_id = svc.runner.store.resume_of(job.id)["lab_run_id"]
    with SqliteState(settings.state.path) as state:
        before = state.sql("SELECT COUNT(*) FROM lab_trials WHERE run_id = ?", [run_id])
    assert before[0][0] == 3  # the trial in hand finished and is kept
    fresh = _exit_and_restart(svc, settings, source)
    try:
        result = _ended(fresh, job.id).result
        with SqliteState(settings.state.path) as state:
            runs = state.sql("SELECT id, verdict, error, manifest_json FROM lab_runs")
            trials = state.sql(
                "SELECT trial_index FROM lab_trials WHERE run_id = ? ORDER BY trial_index", [run_id]
            )
        assert [(r["id"], r["error"]) for r in runs] == [(run_id, None)]
        assert runs[0]["verdict"] in ("pass", "fail")
        assert '"resumed"' in runs[0]["manifest_json"]
        assert [t[0] for t in trials] == list(range(len(trials)))
        assert gate.calls == len(trials)
        again = _ended(fresh, fresh.lab.submit_lab_run(_lab_request()).id).result
        assert again["best_params"] == result["best_params"]
        assert again["best_score"] == pytest.approx(result["best_score"])
    finally:
        fresh.shutdown()
    assert _crash_records(settings) == 0


def test_a_lab_run_is_waited_for_by_default(serial, seeded, monkeypatch):
    gate = _Gate(at=2)
    _gate_objective(monkeypatch, gate)
    svc = _fresh(serial, make_fake_source())
    try:
        job = svc.lab.submit_lab_run(_lab_request())
        assert gate.waiting.wait(WAIT)
        svc.drain.start(_request(), actor="test")
        assert not _drained(svc)
        gate.release.set()
        assert wait_until(lambda: _drained(svc), WAIT)
        assert svc.runner.store.get(job.id).status == "succeeded"
    finally:
        gate.release.set()
        svc.shutdown()


def test_a_sweep_goes_on_with_the_combinations_left(serial, seeded, monkeypatch):
    import stonks.app.sweep as sweep_mod

    done: list[str] = []
    waiting, release = threading.Event(), threading.Event()
    inner = sweep_mod.execute_lab_run

    def lab_run(*args: Any, **kwargs: Any) -> Any:
        done.append("run")
        if len(done) == 1:
            waiting.set()
            assert release.wait(WAIT)
        return inner(*args, **kwargs)

    monkeypatch.setattr(sweep_mod, "execute_lab_run", lab_run)
    source = FakeDataSource()
    svc = _fresh(serial, source)
    request = SweepRequest(
        strategies=["momentum", "buy_and_hold"],
        universe=["UP.US", "DOWN.US"],
        start=date(2025, 10, 1),
        end=date(2026, 4, 1),
        budget=2,
        survival_tests=["oos"],
        hypothesis="Winners keep winning for months",
        premortem="Chop",
    )
    job = svc.lab.submit_sweep(request)
    assert waiting.wait(WAIT)
    _park(svc, release.set, long_jobs="checkpoint")
    assert len(svc.runner.store.resume_of(job.id)["sweep_rows"]) == 1
    fresh = _exit_and_restart(svc, serial, source)
    try:
        result = _ended(fresh, job.id).result
        assert len(result["rows"]) == len(done)
        assert len(done) >= 2
    finally:
        fresh.shutdown()
    assert _crash_records(serial) == 0


# ---- a universe ensure that failed (REQ-DATA-ENS-13) --------------------------------------


@pytest.mark.parametrize(
    ("failing", "status"), [(TICKERS, "failed"), (TICKERS[1:], "succeeded")], ids=["all", "some"]
)
def test_a_universe_ensure_that_failed_for_every_ticker_is_a_failed_job(
    settings, seeded, monkeypatch, failing, status
):
    from stonks.ingest.sources.base import DataSourceError

    source = BlockingSource(TICKERS, hold="")
    fetch = source.fetch_prices

    def refuse(ticker, since=None, until=None):
        if ticker in failing:
            raise DataSourceError("422 for /api/eod")
        return fetch(ticker, since, until)

    monkeypatch.setattr(source, "fetch_prices", refuse)
    svc = _fresh(settings, source)
    try:
        svc.universes.create(UniverseCreate(id="three", kind="list", spec={"tickers": TICKERS}))
        svc.universes.refresh("three")
        request = EnsureDataRequest(start=date(2026, 4, 1), end=date(2026, 4, 1))
        job = svc.universes.submit_ensure("three", request)
        assert wait_until(lambda: svc.runner.store.get(job.id).is_terminal, WAIT)
        done = svc.runner.store.get(job.id)
        assert done.status == status
        # the counts stay readable either way
        assert done.result["tickers_failed"] == len(failing)
        if status == "succeeded":
            assert (done.error, done.result["tickers_fetched"]) == (None, 1)
        else:
            assert done.error.startswith("The data provider could not supply 3 of 3 items.")
            assert "422" in done.error_detail
    finally:
        svc.shutdown()


def test_an_ensure_whose_rest_failed_after_a_restart_keeps_its_first_part(settings, seeded):
    """The tickers fetched before the restart count: partly failed, not failed."""
    from stonks.ingest.sources.base import DataSourceError

    source = BlockingSource(TICKERS, hold="AAA.US")
    svc = _fresh(settings, source)
    svc.universes.create(UniverseCreate(id="three", kind="list", spec={"tickers": TICKERS}))
    svc.universes.refresh("three")
    job = svc.universes.submit_ensure(
        "three", EnsureDataRequest(start=date(2026, 4, 1), end=date(2026, 4, 1))
    )
    assert source.waiting.wait(WAIT)
    _park(svc, source.release.set)

    class Down(BlockingSource):
        def fetch_prices(self, ticker, since=None, until=None):  # type: ignore[override]
            raise DataSourceError("422 for /api/eod")

    fresh = _exit_and_restart(svc, settings, Down(TICKERS, hold=""))
    try:
        report = _ended(fresh, job.id).result
        assert (report["tickers_fetched"], report["tickers_failed"]) == (1, 2)
    finally:
        fresh.shutdown()
