"""Built-in scheduler actions against real (temporary) stores. Hermetic:
the ingest source is a fake, nothing leaves the process."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.config import Settings
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sources.base import DataSource
from stonks.notify import Notification, Notifier
from stonks.scheduling import local as jobs_mod
from stonks.scheduling.jobs import JobSpec, RunContext
from stonks.scheduling.local import LOCAL_ACTIONS
from stonks.scheduling.triggers import Fire, SessionTrigger
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

get_action = LOCAL_ACTIONS.get


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, n: Notification) -> None:
        self.sent.append(n)


class FakeSource(DataSource):
    source_id = "fake"

    def __init__(self) -> None:
        self.calls: list[tuple[str, date | None, date | None]] = []

    def list_tickers(self, exchange: str) -> list[str]:
        return []

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        self.calls.append((ticker, since, until))
        return [
            RawPriceBar(
                ticker=ticker, date=until, open=1, high=1, low=1, close=1, adj_close=1, volume=10
            )
        ]

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings(
        lake={"path": tmp_path / "lake.duckdb"},
        state={"path": tmp_path / "state.sqlite"},
        registry={"artifacts_dir": tmp_path / "artifacts"},
        production={"universe": ["AAPL.US", "MSFT.US"]},
        notify={"backends": []},
    )
    with DuckDBLake(s.lake.path) as lake:
        lake.migrate()
    with SqliteState(s.state.path) as state:
        state.migrate()
    return s


def _ctx(settings, action: str, as_of: date, **params) -> tuple[RunContext, Recorder]:
    notifier = Recorder()
    spec = JobSpec(action, action, SessionTrigger("XNYS"), params=params)
    at = datetime(as_of.year, as_of.month, as_of.day, 21, tzinfo=UTC)
    ctx = RunContext(
        spec=spec,
        fire=Fire(at, as_of, as_of.isoformat()),
        run_id="srun_test",
        now=at,
        settings=settings,
        notifier=notifier,
    )
    return ctx, notifier


def _tick_rows(settings) -> list:
    with SqliteState(settings.state.path) as s:
        return s.sql("SELECT id, status FROM tick_runs")


def test_tick_skips_when_the_whole_universe_is_closed(settings):
    ctx, _ = _ctx(settings, "tick", date(2026, 11, 26))  # Thanksgiving
    out = get_action("tick")(ctx)
    assert out.status == "skipped" and out.detail["reason"] == "market_closed"
    assert _tick_rows(settings) == []


def test_tick_runs_on_a_trading_day_for_the_fire_date(settings):
    ctx, _ = _ctx(settings, "tick", date(2026, 9, 25))
    out = get_action("tick")(ctx)
    assert out.status == "succeeded"
    assert out.detail["tick_id"].startswith("tick_2026-09-25_")
    assert len(_tick_rows(settings)) == 1


def test_a_scheduled_tick_while_another_process_ticks_is_skipped_with_the_reason(
    settings, monkeypatch
):
    """REQ-PORT-TICK-9: the local scheduler shares the install's tick lock
    with the API and the CLI; a refused start is a skip, never an error."""
    from stonks.production.tick_lock import tick_lock

    monkeypatch.setattr("stonks.production.tick_lock.TICK_LOCK_WAIT_SECONDS", 0.0)
    ctx, _ = _ctx(settings, "tick", date(2026, 9, 25))
    with SqliteState(settings.state.path) as state:
        state.migrate()
        with tick_lock(state):
            out = get_action("tick")(ctx)
    assert out.status == "skipped" and out.detail["reason"] == "tick_running"
    assert "try again when it ends" in out.detail["error"]
    assert _tick_rows(settings) == []


def test_tick_with_crypto_in_the_universe_runs_on_weekends(settings):
    ctx, _ = _ctx(settings, "tick", date(2026, 9, 26), tickers=["AAPL.US", "BTC-USD.CC"])
    assert get_action("tick")(ctx).status == "succeeded"


@pytest.mark.parametrize(("params", "scoped"), [({}, False), ({"tickers": ["BTC-USD.CC"]}, True)])
def test_a_tick_job_with_its_own_tickers_runs_scoped(settings, monkeypatch, params, scoped):
    """TO-04: ``params.tickers`` narrows the tick, so holdings outside it
    are left alone; the configured universe runs the full tick."""
    from stonks.production import settings_builder

    seen: list[bool] = []
    real = settings_builder.build_tick_runtime

    def spy(settings_, universe, *, scoped=False, **kw):
        seen.append(scoped)
        return real(settings_, universe, scoped=scoped, **kw)

    monkeypatch.setattr(settings_builder, "build_tick_runtime", spy)
    ctx, _ = _ctx(settings, "tick", date(2026, 9, 25), **params)
    assert get_action("tick")(ctx).status == "succeeded"
    assert seen == [scoped]


def test_a_tick_that_fails_before_it_starts_is_not_taken_as_alerted(settings, monkeypatch):
    """Only a failure inside ``run_tick`` was alerted by the tick. When the
    book plan cannot even be built, the scheduler must alert, so the
    action raises instead of returning ``alerted=True``."""
    from stonks.production import settings_builder

    def broken(self, state, *, dry_run=False):
        raise RuntimeError("subscriptions unreadable")

    monkeypatch.setattr(settings_builder.TickRuntime, "plan_for", broken)
    ctx, _ = _ctx(settings, "tick", date(2026, 9, 25))
    with pytest.raises(RuntimeError, match="subscriptions unreadable"):
        get_action("tick")(ctx)
    assert _tick_rows(settings) == []


def test_a_tick_whose_row_insert_fails_is_not_taken_as_alerted(settings, monkeypatch):
    """``database is locked`` before the tick row exists: ``run_tick`` never
    reached its error handler, so it did not alert (review wave 2)."""
    import sqlite3

    from stonks.production import tick as tick_mod

    def locked(**_kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(tick_mod, "run_tick", locked)
    ctx, _ = _ctx(settings, "tick", date(2026, 9, 25))
    out = get_action("tick")(ctx)
    assert out.status == "failed" and not out.alerted
    assert "database is locked" in out.detail["error"]


def test_a_tick_that_fails_after_its_row_was_alerted(settings, monkeypatch):
    from stonks.production import tick as tick_mod

    def fails_inside(**kw):
        kw["state"].execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES ('t1', 'x', 'error')"
        )
        raise RuntimeError("broker down")

    monkeypatch.setattr(tick_mod, "run_tick", fails_inside)
    ctx, _ = _ctx(settings, "tick", date(2026, 9, 25))
    out = get_action("tick")(ctx)
    assert out.status == "failed" and out.alerted


def test_tick_skip_can_be_disabled(settings):
    # Thanksgiving 2025: a closed day in the past (a future tick is refused)
    ctx, _ = _ctx(settings, "tick", date(2025, 11, 27), skip_closed_days=False)
    assert get_action("tick")(ctx).status == "succeeded"


def test_ingest_metadata_pulls_corporate_actions_for_the_universe(settings, monkeypatch):
    """TO-05: splits and dividends come from the metadata ingest, so it is
    a scheduled job of its own."""
    seen: list[str] = []

    class MetaSource(FakeSource):
        def fetch_metadata(self, ticker):
            from stonks.ingest.metadata_bundle import MetadataBundle

            seen.append(ticker)
            return MetadataBundle()

    monkeypatch.setattr(jobs_mod, "build_source", lambda sid, cfg: MetaSource())
    ctx, _ = _ctx(settings, "ingest_metadata", date(2026, 9, 25))
    out = get_action("ingest_metadata")(ctx)
    assert out.status == "succeeded", out.detail
    assert sorted(seen) == ["AAPL.US", "MSFT.US"]
    assert out.detail["tickers_ok"] == 2


def test_ingest_prices_for_the_lookback_window(settings, monkeypatch):
    source = FakeSource()
    monkeypatch.setattr(jobs_mod, "build_source", lambda sid, cfg: source)
    as_of = date(2026, 9, 25)
    ctx, _ = _ctx(settings, "ingest_prices", as_of, lookback_days=3)
    out = get_action("ingest_prices")(ctx)
    assert out.status == "succeeded" and out.detail["tickers_ok"] == 2
    assert source.calls[0] == ("AAPL.US", as_of - timedelta(days=3), as_of)
    with DuckDBLake(settings.lake.path) as lake:
        assert len(lake.sql("SELECT * FROM prices")) == 2


def test_the_daily_ingest_covers_a_ticker_held_outside_the_universe(settings, monkeypatch):
    """Review 179: a stock bought by hand is refreshed like the universe."""
    source = FakeSource()
    monkeypatch.setattr(jobs_mod, "build_source", lambda sid, cfg: source)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status)"
            " VALUES ('t1', '2026-09-24T21:00:00', 'ok')"
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (tick_id, taken_at, cash, positions_json, total_value,"
            " as_of, portfolio_id) VALUES ('t1', '2026-09-24T21:00:00+00:00', 0, ?, 0,"
            " '2026-09-24', 'pf_default')",
            ['{"HAND.US": 3}'],
        )
    ctx, _ = _ctx(settings, "ingest_prices", date(2026, 9, 25))
    out = get_action("ingest_prices")(ctx)
    assert out.status == "succeeded", out.detail
    assert [c[0] for c in source.calls] == ["AAPL.US", "MSFT.US", "HAND.US"]


def test_ingest_skips_closed_days(settings, monkeypatch):
    source = FakeSource()
    monkeypatch.setattr(jobs_mod, "build_source", lambda sid, cfg: source)
    ctx, _ = _ctx(settings, "ingest_prices", date(2026, 9, 26))  # Saturday
    assert get_action("ingest_prices")(ctx).status == "skipped"
    assert source.calls == []


def _traded_before(settings) -> None:
    """A trading run happened here, so an empty lake is lost data, not a
    fresh install (REQ-OPS-HLT-17)."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status)"
            " VALUES ('t-before', '2026-09-24T21:00:00+00:00', 'ok')"
        )


def test_health_failure_alerts_itself(settings):
    _traded_before(settings)
    ctx, notifier = _ctx(settings, "health", date(2026, 9, 25))
    out = get_action("health")(ctx)  # no bars at all -> stale
    assert out.status == "failed" and out.alerted
    assert "freshness:AAPL.US" in out.detail["failed_checks"]
    assert "risk_halts" in out.detail["failed_checks"]  # the operational halt it opened
    assert len(notifier.sent) == 1


def test_health_repeats_no_alert_for_the_same_failure(settings):
    _traded_before(settings)
    ctx, notifier = _ctx(settings, "health", date(2026, 9, 25))
    get_action("health")(ctx)
    later = replace(ctx, now=ctx.now + timedelta(hours=4))
    out = get_action("health")(later)
    assert out.status == "failed" and out.alerted  # the scheduler adds no alert of its own
    assert len(notifier.sent) == 1


def test_health_on_a_fresh_install_says_no_data_yet_and_stays_quiet(settings):
    """REQ-OPS-HLT-17: no bar and no trading run yet is not a failure."""
    ctx, notifier = _ctx(settings, "health", date(2026, 9, 25))
    out = get_action("health")(ctx)
    assert out.status == "succeeded", out.detail
    assert notifier.sent == []


def test_report_writes_html(settings, tmp_path):
    out_path = tmp_path / "r" / "report.html"
    ctx, _ = _ctx(settings, "report", date(2026, 9, 25), out=str(out_path))
    out = get_action("report")(ctx)
    assert out.status == "succeeded"
    assert out_path.read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html")


def test_in_process_live_jobs_read_the_lake_the_server_holds(settings):
    """Inside ``stonks serve`` the lake is open read-write in the same
    process, so a separate read-only open is refused. The live reconcile
    must still see the splits (and the stops their ATR) through the
    server's own lake, not fall back to raw fills."""
    from contextlib import contextmanager

    import pandas as pd

    from stonks.scheduling.in_process import InProcessExecutor

    held = DuckDBLake(settings.lake.path)  # the server's connection
    try:
        held.upsert_stock_splits(
            pd.DataFrame(
                {"ticker": ["AAPL.US"], "date": [pd.Timestamp("2026-06-01")], "ratio": [4.0]}
            )
        )

        class Context:
            @contextmanager
            def lake(self):
                yield DuckDBLake(settings.lake.path)

        class Services:
            context = Context()

        ctx, _ = _ctx(settings, "live_reconcile", date(2026, 9, 25))
        ctx = RunContext(**{**ctx.__dict__, "executor": InProcessExecutor(Services())})
        actions = jobs_mod._lake_actions(ctx)(["AAPL.US"])
        assert actions is not None and actions.for_ticker("AAPL.US")
    finally:
        held.close()
