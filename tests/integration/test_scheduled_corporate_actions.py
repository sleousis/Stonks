"""The nightly ``ingest_metadata`` job brings the splits and dividends the
daily run applies. The job runs as shipped (its default source), against a
fake Yahoo ticker, and the tick after it moves the held shares."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.config import Settings
from stonks.ingest.sources.yahoo import YahooDataSource
from stonks.notify import Notification, Notifier
from stonks.production.tick import TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.scheduling import local as jobs_mod
from stonks.scheduling.config import SchedulerConfig, default_jobs
from stonks.scheduling.jobs import JobOutcome, JobSpec, RunContext
from stonks.scheduling.local import LOCAL_ACTIONS, LocalExecutor
from stonks.scheduling.runs import RunStore
from stonks.scheduling.scheduler import Scheduler
from stonks.scheduling.triggers import Fire, SessionTrigger
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.test_production_tick_corporate_actions import Holder, _register
from tests.integration.test_production_tick_late_corporate_actions import (
    _bars,
    _dividend,
    _snapshot,
    _split,
)

EX = date(2026, 3, 18)
PAID = date(2026, 3, 19)


def _series(events: dict[date, float]) -> pd.Series:
    index = pd.DatetimeIndex([pd.Timestamp(d) for d in events]).tz_localize("America/New_York")
    return pd.Series(list(events.values()), index=index, dtype=float)


class FakeTicker:
    """One Yahoo ticker as ``yfinance`` serves it: dividends are restated for
    every later split."""

    def __init__(self, splits=None, dividends=None, info=None):
        self._splits = _series(splits or {})
        self._dividends = _series(dividends or {})
        self._info = {"quoteType": "EQUITY", "currency": "USD"} if info is None else info

    def get_splits(self, period="max"):
        return self._splits

    def get_dividends(self, period="max"):
        return self._dividends

    @property
    def info(self):
        if isinstance(self._info, Exception):
            raise self._info
        return self._info


class _Quiet(Notifier):
    def _send(self, n: Notification) -> None:
        pass


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings(
        lake={"path": tmp_path / "lake.duckdb"},
        state={"path": tmp_path / "state.sqlite"},
        registry={"artifacts_dir": tmp_path / "artifacts"},
        production={"universe": ["HELD.US"]},
        notify={"backends": []},
    )
    with DuckDBLake(s.lake.path) as lake:
        lake.migrate()
        # 100 a share to the day before the 4:1 split, 25 from its ex-date on
        _bars(lake, "HELD.US", "2026-03-02", "2026-03-17", 100.0)
        _bars(lake, "HELD.US", EX, "2026-04-01", 25.0)
    with SqliteState(s.state.path) as state:
        state.migrate()
    return s


def _run_job(settings, monkeypatch, ticker: FakeTicker, as_of: date = PAID) -> JobOutcome:
    """The shipped ``ingest_metadata`` job, unchanged, on ``as_of``."""
    source = YahooDataSource(
        ticker_factory=lambda symbol: ticker,
        min_request_interval_seconds=0.0,
        retry_backoff_seconds=0.0,
    )
    monkeypatch.setattr(jobs_mod, "build_source", lambda sid, cfg: source)
    [job] = [j for j in default_jobs() if j.name == "ingest_metadata"]
    at = datetime(as_of.year, as_of.month, as_of.day, 21, tzinfo=UTC)
    ctx = RunContext(
        spec=JobSpec(job.name, job.action, SessionTrigger("XNYS"), params=dict(job.params)),
        fire=Fire(at, as_of, as_of.isoformat()),
        run_id="srun_test",
        now=at,
        settings=settings,
        notifier=_Quiet(),
    )
    return LOCAL_ACTIONS.get(job.action)(ctx)


def test_the_shipped_job_stores_the_split_and_the_next_tick_moves_the_held_shares(
    settings, monkeypatch
):
    out = _run_job(settings, monkeypatch, FakeTicker(splits={EX: 4.0}, dividends={PAID: 0.5}))
    assert out.status == "succeeded" and out.detail["tickers_ok"] == 1

    with DuckDBLake(settings.lake.path) as lake, SqliteState(settings.state.path) as state:
        assert lake.sql("SELECT ticker, date, ratio FROM stock_splits").values.tolist() == [
            ["HELD.US", pd.Timestamp(EX), 4.0]
        ]
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        _register(registry, Holder)
        _snapshot(state, "2026-03-17", {"HELD.US": 10.0})
        for as_of in (PAID, PAID, date(2026, 3, 20)):  # reruns change nothing
            run_tick(
                state,
                lake,
                registry,
                TickSettings(universe=["HELD.US"], initial_cash=0.0),
                as_of=as_of,
            )
            row = state.sql("SELECT * FROM portfolio_snapshots ORDER BY as_of DESC, id DESC")[0]
            assert json.loads(row["positions_json"]) == {"HELD.US": 40.0}
            assert row["cash"] == pytest.approx(40 * 0.5)
            assert row["total_value"] == pytest.approx(10 * 100.0 + 40 * 0.5)


def test_a_dividend_before_the_split_is_stored_per_share_of_its_own_day(settings, monkeypatch):
    """Yahoo serves 0.25 for the 1.00 paid before a 4:1 split."""
    before = date(2026, 3, 10)
    _run_job(settings, monkeypatch, FakeTicker(splits={EX: 4.0}, dividends={before: 0.25, EX: 0.5}))
    with DuckDBLake(settings.lake.path) as lake:
        rows = lake.sql("SELECT ex_date, amount FROM dividends ORDER BY ex_date")
    assert [(r.ex_date.date(), r.amount) for r in rows.itertuples()] == [(before, 1.0), (EX, 0.5)]


def test_an_event_another_source_stored_is_neither_rewritten_nor_stored_twice(
    settings, monkeypatch
):
    """The stored amount stays to the last digit, its declaration day too, and
    the same split dated one day apart is one split."""
    with DuckDBLake(settings.lake.path) as lake:
        _split(lake, "HELD.US", date(2026, 3, 17), 4.0)
        _dividend(lake, "HELD.US", PAID, 0.51)
        lake.con.execute("UPDATE dividends SET declaration_date = DATE '2026-03-01'")

    _run_job(settings, monkeypatch, FakeTicker(splits={EX: 4.0}, dividends={PAID: 0.5}))

    with DuckDBLake(settings.lake.path) as lake:
        splits = lake.sql("SELECT date FROM stock_splits")
        assert [d.date() for d in splits["date"]] == [date(2026, 3, 17)]
        [row] = lake.sql("SELECT amount, declaration_date FROM dividends").itertuples()
        assert row.amount == 0.51
        assert row.declaration_date.date() == date(2026, 3, 1)


def test_a_split_is_stored_when_the_company_details_cannot_be_read(settings, monkeypatch):
    """The details page fails far more often than the price history. The run
    still says the ticker failed, so the gap in the details shows."""
    out = _run_job(settings, monkeypatch, FakeTicker(splits={EX: 4.0}, info=ValueError("no page")))
    assert out.detail["tickers_failed"] == 1
    with DuckDBLake(settings.lake.path) as lake:
        assert len(lake.sql("SELECT * FROM stock_splits")) == 1
        # the splits did arrive: the price run may rescale the older bars
        assert lake.sql("SELECT * FROM corporate_action_failures").empty


def test_a_failed_split_fetch_fails_the_ticker_and_is_remembered(settings, monkeypatch):
    class NoSplits(FakeTicker):
        def get_splits(self, period="max"):
            return None  # what yfinance keeps when its price fetch failed

    out = _run_job(settings, monkeypatch, NoSplits())
    assert out.detail["tickers_failed"] == 1
    with DuckDBLake(settings.lake.path) as lake:
        assert list(lake.sql("SELECT ticker FROM corporate_action_failures")["ticker"]) == [
            "HELD.US"
        ]


# ---- a night on which one ticker cannot be read ---------------------------------------


class Unreadable(FakeTicker):
    """Its splits cannot be read for the first ``nights`` tries."""

    def __init__(self, tries: float, **kw):
        super().__init__(**kw)
        self.left = tries

    def get_splits(self, period="max"):
        self.left -= 1
        return None if self.left >= 0 else super().get_splits(period)


class _Alerts(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, n: Notification) -> None:
        self.sent.append(n)


def _run_scheduled(settings, monkeypatch, tickers: dict[str, FakeTicker]):
    """The shipped job through the scheduler, retries and alert included.
    Returns its run, the tickers each try asked for and what was alerted."""
    asked: list[list[str]] = []

    def source(sid, cfg):
        asked.append([])

        def ticker(symbol: str) -> FakeTicker:
            if symbol not in asked[-1]:
                asked[-1].append(symbol)
            return tickers[symbol]

        return YahooDataSource(
            ticker_factory=ticker, min_request_interval_seconds=0.0, retry_backoff_seconds=0.0
        )

    monkeypatch.setattr(jobs_mod, "build_source", source)
    [job] = [j for j in default_jobs() if j.name == "ingest_metadata"]
    spec = JobSpec(job.name, job.action, SessionTrigger("XNYS"), retries=job.retries)
    alerts, waits = _Alerts(), []
    scheduler = Scheduler(
        [spec],
        RunStore(settings.state.path),
        settings=settings,
        notifier=alerts,
        executor=LocalExecutor(),
        config=SchedulerConfig(),
        sleep=lambda seconds: bool(waits.append(seconds)),
    )
    at = datetime(PAID.year, PAID.month, PAID.day, 21, tzinfo=UTC)
    run = scheduler.run_one(spec, Fire(at, PAID, PAID.isoformat()))
    return run, asked, alerts.sent


@pytest.fixture
def held(settings) -> Settings:
    """HELD.US is held, OTHER.US only in the universe."""
    settings.production.universe = ["HELD.US", "OTHER.US"]
    with SqliteState(settings.state.path) as state:
        _snapshot(state, "2026-03-17", {"HELD.US": 10.0})
    return settings


def test_an_unread_split_of_a_held_ticker_is_asked_for_again_the_same_night(held, monkeypatch):
    """The other ticker works, so the run is only partial. The job still
    tries again, and only for the ticker it could not read."""
    split = Unreadable(1, splits={EX: 4.0})
    run, asked, alerts = _run_scheduled(held, monkeypatch, {"HELD": split, "OTHER": FakeTicker()})

    assert run.status == "succeeded"
    assert asked == [["HELD", "OTHER"], ["HELD"]]
    assert alerts == []
    with DuckDBLake(held.lake.path) as lake:
        assert len(lake.sql("SELECT * FROM stock_splits WHERE ticker = 'HELD.US'")) == 1


def test_a_held_ticker_that_stays_unread_fails_the_job_and_alerts(held, monkeypatch):
    never = Unreadable(float("inf"), splits={EX: 4.0})
    run, asked, alerts = _run_scheduled(held, monkeypatch, {"HELD": never, "OTHER": FakeTicker()})

    assert run.status == "failed"
    assert len(asked) == 4  # the first try and 3 retries
    [alert] = alerts
    assert "1 held ticker" in alert.message and "wrong" in alert.message
    # admins read the alert and the run, and holdings are private
    assert "HELD" not in str(alert) and "HELD" not in str(run.detail)


def test_an_unread_ticker_nobody_holds_does_not_fail_the_job(held, monkeypatch):
    never = Unreadable(float("inf"))
    run, asked, alerts = _run_scheduled(held, monkeypatch, {"HELD": FakeTicker(), "OTHER": never})

    assert run.status == "succeeded" and run.detail["tickers_failed"] == 1
    assert run.detail["events_unread"] == 1
    assert len(asked) == 1 and alerts == []


def test_company_details_that_cannot_be_read_do_not_fail_the_job(held, monkeypatch):
    """The splits arrived. The details page fails far more often."""
    no_page = FakeTicker(splits={EX: 4.0}, info=ValueError("no page"))
    run, asked, alerts = _run_scheduled(held, monkeypatch, {"HELD": no_page, "OTHER": FakeTicker()})

    assert run.status == "succeeded" and run.detail["tickers_failed"] == 1
    assert len(asked) == 1 and alerts == []
