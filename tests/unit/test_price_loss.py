"""Losing the vendor of the daily bars (REQ-DATA-LOSS-2, REQ-DATA-LOSS-4,
owner decision DATA11): what real money and other portfolios may still do."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from stonks.config import Settings
from stonks.core.interval import Interval
from stonks.engine.crash_guard import ENGINE_ACTOR
from stonks.production.halts import escalate_halt, list_halts, run_health, trip_halt
from stonks.production.hooks import GateContext, run_gates
from stonks.production.price_loss import (
    VENDOR_ACTOR,
    PriceEvidence,
    stale_positions,
    sync_vendor_halt,
    vendor_checks,
    watch_book,
    watch_vendor,
)
from stonks.store.lake import DuckDBLake

#: A Thursday evening: with no prices job on record, the last session counted
#: as full is Wednesday 2026-03-18.
NOW = datetime(2026, 3, 19, 22, 0, tzinfo=UTC)
WED, TUE = "2026-03-18", "2026-03-17"
EODHD = ["eodhd"]


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb")
    lk.migrate()
    yield lk
    lk.close()


def _bars(lake, ticker, last, source="eodhd", days=5):
    stamps = pd.bdate_range(end=last, periods=days)
    lake.upsert_bars(
        pd.DataFrame(
            {"ticker": ticker, "timestamp": stamps, "open": 10.0, "high": 10.0, "low": 10.0,
             "close": 10.0, "adj_close": 10.0, "volume": 1000}
        ),
        Interval.DAY_1, source=source,
    )  # fmt: skip


def _watch(lake, *tickers, **kwargs):
    return watch_vendor(lake, tickers, EODHD, NOW, **kwargs)


def test_a_source_that_gave_the_last_session_is_there(lake):
    _bars(lake, "A.US", WED)
    watch = _watch(lake, "A.US")
    assert watch.markets == {"US"} and not watch.lost and not watch.gone
    assert watch.held_back(["A.US"]) == frozenset()


def test_a_full_session_without_bars_means_it_is_gone(lake):
    _bars(lake, "A.US", TUE)
    watch = _watch(lake, "A.US")
    assert watch.gone
    assert watch.held_back(["A.US"]) == {"A.US"}
    assert "EODHD" in watch.reason and WED in watch.reason


def test_one_quiet_ticker_is_not_a_lost_source(lake):
    _bars(lake, "A.US", WED)
    _bars(lake, "QUIET.US", TUE)
    assert not _watch(lake, "QUIET.US").lost


def test_one_lost_market_of_two_holds_its_own_tickers_only(lake):
    _bars(lake, "A.US", WED)
    _bars(lake, "B.LSE", TUE)
    watch = _watch(lake, "A.US", "B.LSE")
    assert not watch.gone
    assert watch.held_back(["A.US", "B.LSE"]) == {"B.LSE"}


def test_a_weekend_is_not_a_missing_session(lake):
    _bars(lake, "A.US", "2026-03-20")
    sunday = datetime(2026, 3, 22, 18, 0, tzinfo=UTC)
    assert not watch_vendor(lake, ["A.US"], EODHD, sunday).lost


def test_a_session_is_judged_once_the_prices_job_has_asked(lake, state):
    _bars(lake, "A.US", WED)
    after_thursday = datetime(2026, 3, 19, 21, 0, tzinfo=UTC)
    assert not watch_vendor(lake, ["A.US"], EODHD, after_thursday, state=state).lost
    state.execute(
        "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, status,"
        " instance_id, started_at) VALUES ('r1', 'ingest_prices', 'ingest_prices', 'k',"
        " '2026-03-19T20:30:00+00:00', 'failed', 'i', '2026-03-19T20:30:01+00:00')"
    )
    lost = watch_vendor(lake, ["A.US"], EODHD, after_thursday, state=state)
    assert lost.gone and lost.lost[0].due == date(2026, 3, 19)


def test_a_bar_from_the_fallback_is_named(lake):
    _bars(lake, "A.US", WED)
    _bars(lake, "B.US", TUE)
    _bars(lake, "B.US", WED, source="yahoo", days=1)
    watch = _watch(lake, "A.US", "B.US")
    assert watch.other_source == {"B.US": "yahoo"}
    assert watch.held_back(["A.US", "B.US"]) == {"B.US"}
    _bars(lake, "B.US", WED, days=1)  # EODHD is back and writes the same day
    assert not _watch(lake, "B.US").other_source


def test_a_fallback_that_wrote_the_same_day_last_is_the_source(lake):
    _bars(lake, "A.US", WED)
    _bars(lake, "A.US", WED, source="yahoo")
    assert _watch(lake, "A.US").other_source == {"A.US": "yahoo"}


def test_bars_with_no_recorded_source_are_not_judged(lake):
    _bars(lake, "OLD.US", TUE, source=None)
    watch = _watch(lake, "OLD.US")
    assert not watch.markets and not watch.other_source and not watch.gone


def test_an_unreadable_lake_holds_real_money_back(state):
    broken = SimpleNamespace()
    watch = watch_book(broken, ["A.US"], EODHD, NOW, state=state, as_of=NOW.date())  # type: ignore[arg-type]
    assert watch.gone and "could not check" in watch.reason
    assert sync_vendor_halt(state, "pf_default", watch, on=NOW.date()) is None
    assert not list_halts(state, on=NOW.date())


def test_positions_without_a_fresh_price_are_named_with_their_last_day():
    stale = stale_positions(
        ["A.US", "B.US", "C.US", "A.US:2026-06-19:C:100"], {"A.US"}, {"B.US": date(2026, 3, 2)}
    )
    assert stale == {"B.US": date(2026, 3, 2), "C.US": None}


def _gate(state, evidence):
    return run_gates(
        GateContext(
            state=state, as_of=NOW.date(), portfolio_id="pf_default", owner_id=None,
            dry_run=True, prices=evidence,
        )
    )  # fmt: skip


def test_the_gate_stops_buys_and_never_everything(state, lake):
    assert _gate(state, None) is None and _gate(state, PriceEvidence()) is None
    stale = _gate(state, PriceEvidence(stale={"B.US": date(2026, 3, 2)}))
    assert stale is not None and stale.halt == "buys" and stale.gate == "price_loss"
    assert "B.US" in stale.reason and "2026-03-02" in stale.reason
    _bars(lake, "A.US", TUE)
    gone = _gate(state, PriceEvidence(vendor=_watch(lake, "A.US")))
    assert gone is not None and gone.halt == "buys" and "EODHD" in gone.reason


def test_the_stored_halt_opens_once_and_closes_when_the_bars_are_back(state, lake):
    _bars(lake, "A.US", TUE)
    first = sync_vendor_halt(state, "pf_default", _watch(lake, "A.US"), on=NOW.date())
    again = sync_vendor_halt(state, "pf_default", _watch(lake, "A.US"), on=NOW.date())
    assert first is not None and again is not None and first.id == again.id
    assert first.halt == "buys" and first.tripped_by == VENDOR_ACTOR
    _bars(lake, "A.US", WED)
    assert sync_vendor_halt(state, "pf_default", _watch(lake, "A.US"), on=NOW.date()) is None
    assert not list_halts(state, on=NOW.date())


def test_it_never_closes_a_halt_someone_else_opened(state, lake):
    _bars(lake, "A.US", TUE)
    ours = sync_vendor_halt(state, "pf_default", _watch(lake, "A.US"), on=NOW.date())
    assert ours is not None
    # the engine's crash limit turns the open halt of the kind into a stop of everything
    escalate_halt(state, ours.id, actor=ENGINE_ACTOR, reason="the engine crashed")
    _bars(lake, "A.US", WED)
    sync_vendor_halt(state, "pf_default", _watch(lake, "A.US"), on=NOW.date())
    [left] = list_halts(state, on=NOW.date())
    assert left.halt == "all" and left.tripped_by == ENGINE_ACTOR


# ---- health ------------------------------------------------------------------------


def test_health_halts_real_money_only_and_lifts_it(state, lake, monkeypatch, tmp_path):
    settings = Settings()
    settings.scheduler.enabled = False
    # The freshness check counts missed sessions (REQ-DATA-FRESH-4) and halts
    # buys everywhere on its own. Leave it room so only the vendor check acts.
    settings.production.health.max_missed_sessions = 5
    monkeypatch.setattr(
        "stonks.production.live.real_money.real_money_portfolios", lambda *_: ["pf_live"]
    )
    _bars(lake, "A.US", TUE)

    def health():
        return run_health(
            state, lake, ["A.US"], settings.production.health, now=NOW, settings=settings
        )

    report = health()
    [check] = [c for c in report.checks if c.name == "vendor_prices"]
    assert not check.ok and not check.warning and "US" in check.detail
    [halt] = list_halts(state, on=NOW.date())
    assert (halt.scope, halt.portfolio_id, halt.halt) == ("portfolio", "pf_live", "buys")
    _bars(lake, "A.US", WED)
    health()
    assert not list_halts(state, on=NOW.date())


def test_one_late_ticker_fails_health_and_stops_nobody_until_the_age_limit(state, lake):
    """REQ-DATA-FRESH-2 and -4: a missed session fails the check at once. The
    halt for everyone waits until the last bar is also too old."""
    _bars(lake, "A.US", WED)
    _bars(lake, "QUIET.US", TUE)
    config = Settings().production.health

    def health(now):
        report = run_health(state, lake, ["A.US", "QUIET.US"], config, now=now)
        return {c.name: c for c in report.checks}, list_halts(state, on=now.date())

    checks, halts = health(NOW)
    assert not checks["freshness:QUIET.US"].ok and checks["freshness:A.US"].ok
    assert halts == []
    # Sunday: Tuesday's bar is five days old, and four are allowed
    _bars(lake, "A.US", "2026-03-20")
    checks, [halt] = health(datetime(2026, 3, 22, 18, 0, tzinfo=UTC))
    assert not checks["freshness:QUIET.US"].ok and checks["freshness:A.US"].ok
    assert (halt.scope, halt.halt) == ("global", "buys") and "QUIET.US" in halt.reason


def test_the_alert_says_trading_stopped_only_when_it_did(state, lake):
    from stonks.production.health import check_health, notify_unhealthy

    sent = []

    class Box:
        def notify(self, notification):
            sent.append(notification)

    config = Settings().production.health
    _bars(lake, "QUIET.US", TUE)
    notify_unhealthy(check_health(state, lake, ["QUIET.US"], config, now=NOW), Box())
    sunday = datetime(2026, 3, 22, 18, 0, tzinfo=UTC)
    notify_unhealthy(check_health(state, lake, ["QUIET.US"], config, now=sunday), Box())
    assert [n.fields["trading_stopped"] for n in sent] == [False, True]


def test_health_warns_while_a_fallback_is_in_use(state, lake):
    _bars(lake, "A.US", WED)
    _bars(lake, "B.US", WED, source="yahoo")
    checks = {c.name: c for c in vendor_checks(state, lake, Settings(), ["A.US", "B.US"], NOW)}
    assert checks["vendor_prices"].ok
    used = checks["price_fallback"]
    assert not used.ok and used.warning and "yahoo" in used.detail and "B.US" in used.detail
    assert "supplies 1 ticker:" in used.detail


def test_an_install_without_the_source_gets_no_check(state, lake):
    _bars(lake, "A.US", WED, source="yahoo")
    assert vendor_checks(state, lake, Settings(), ["A.US"], NOW) == []


def test_the_fallback_is_off_and_only_eodhd_serves_real_money_by_default():
    settings = Settings()
    assert settings.ingest.fallback.sources == {}
    assert settings.production.live.price_sources == ["eodhd"]


def test_a_crash_limit_still_stops_everything_over_an_open_buys_halt(state):
    from stonks.engine import crash_guard

    trip_halt(state, "operational", reason="x", actor=VENDOR_ACTOR, portfolio_id="pf_default",
              on=NOW.date())  # fmt: skip
    limit = crash_guard.CrashLimit()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(crash_guard, "recent_crashes", lambda *_a, **_k: limit.limit)
        with pytest.raises(crash_guard.EngineCrashLoopError):
            crash_guard.check_crash_limit(state, ["pf_default"], now=NOW, limit=limit, notify=False)
    [left] = list_halts(state, on=NOW.date())
    assert left.halt == "all"
