"""The pre-open gap check at a broker with no pre-open quotes (eToro,
Alpaca): an opening ticket is measured against the freshest stored bar
instead of being held for ever, the run leaves an audit row, and the stage
gate report warns that the check was weaker there (REQ-EXEC-TKT-7)."""

from __future__ import annotations

import contextlib
from datetime import UTC, date, datetime

import pandas as pd
import pytest

import tests.integration.test_tick_modes as modes
from stonks.accounts import PortfolioRepository, Scope
from stonks.core.clock import FakeClock
from stonks.core.interval import Interval
from stonks.production.live.gap import (
    PREOPEN_FROM_LAKE_ACTION,
    lake_bar_quotes,
    lake_quote_reader,
)
from stonks.production.live.gates import gate_report, preopen_from_lake_check
from stonks.production.submit import submit_tickets
from stonks.production.tickets import list_tickets
from tests.integration.test_submit_gate import BAND, WINDOWED, _decision, _Quoting
from tests.integration.test_tick_tickets import DAY1, IN_WINDOW, _tick


@pytest.fixture(autouse=True)
def _clean_fakes():
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()
    yield
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()


@pytest.fixture
def world(tmp_path, lake_trending):
    w = modes.World(tmp_path, lake_trending)
    _tick(w, DAY1, WINDOWED)  # one approved buy ticket for UP.US in the live book
    yield w
    w.state.close()


def _reader(world):
    return lake_quote_reader(lambda: contextlib.nullcontext(world.lake))


def _submit(world, *, lake=True, quotes=None):
    def open_broker(portfolio_id: str):
        account = PortfolioRepository(world.state).get(Scope.service("t"), portfolio_id)
        trader = world.traders(account)  # the fake trader gives no quotes
        return _Quoting(trader, quotes) if quotes is not None else trader

    return submit_tickets(world.state, open_broker, clock=FakeClock(IN_WINDOW), risk=BAND,
                          lake_quotes=_reader(world) if lake else None)  # fmt: skip


def _set_close(world, ticker: str, day: date, close: float) -> None:
    world.lake.upsert_prices(pd.DataFrame([{
        "ticker": ticker, "date": day, "open": close, "high": close, "low": close,
        "close": close, "adj_close": close, "volume": 1_000,
    }]))  # fmt: skip


def _audit_rows(world):
    return world.state.sql(
        "SELECT * FROM audit_log WHERE action = ? AND portfolio_id = ?",
        [PREOPEN_FROM_LAKE_ACTION, world.live],
    )


def test_without_a_broker_quote_the_freshest_bar_measures_the_gap(world):
    result = _submit(world)
    [pf] = result.portfolios
    assert (pf.sent, pf.held, pf.gap_held) == (1, 0, ())
    [row] = _audit_rows(world)
    assert "UP.US" in row["details_json"]


def test_a_stored_move_beyond_the_band_still_holds_the_ticket(world):
    _set_close(world, "UP.US", date(2026, 3, 18), _decision(world) * 1.10)
    [pf] = _submit(world).portfolios
    assert pf.sent == 0 and pf.gap_held
    assert world.book.orders == {}
    [alert] = world.state.sql(
        "SELECT body FROM notification_outbox WHERE dedupe_key LIKE 'preopen_gap:%'"
    )
    assert "moved" in alert["body"]


def test_bars_after_the_submit_time_are_never_read(world):
    quotes = lake_bar_quotes(world.lake, ["UP.US", "NONE.US"], IN_WINDOW)
    assert set(quotes) == {"UP.US"}
    [up] = quotes.values()
    assert up.delayed and up.as_of.date() == date(2026, 3, 18)
    assert up.as_of <= IN_WINDOW


def test_a_london_share_is_measured_in_pounds_like_its_decision_price(world):
    from stonks.production.prices import load_prices

    world.lake.con.execute(
        "INSERT INTO bars SELECT 'VOD.LSE', timestamp, interval, open * 30, high * 30,"
        " low * 30, close * 30, adj_close * 30, volume FROM bars WHERE ticker = 'UP.US'"
    )
    world.lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES ('VOD.LSE', 'equity', 'GBX')"
    )
    book = load_prices(world.lake, ["VOD.LSE"], [], date(2026, 3, 18), max_staleness_days=7)
    quote = lake_bar_quotes(world.lake, ["VOD.LSE"], IN_WINDOW)["VOD.LSE"]
    assert quote.reference == pytest.approx(book.prices["VOD.LSE"])


def _add_bar(world, interval: Interval, at: datetime, close: float) -> None:
    world.lake.upsert_bars(pd.DataFrame([{
        "ticker": "UP.US", "timestamp": at, "open": close, "high": close, "low": close,
        "close": close, "adj_close": close, "volume": 1_000,
    }]), interval)  # fmt: skip


def test_a_daily_close_wins_over_the_same_days_intraday_bars(world):
    _set_close(world, "UP.US", date(2026, 3, 17), 50.0)
    world.lake.con.execute("DELETE FROM bars WHERE ticker = 'UP.US' AND timestamp >= '2026-03-18'")
    _add_bar(world, Interval.MIN_1, datetime(2026, 3, 17, 15, 0), 40.0)
    _add_bar(world, Interval.WEEK_1, datetime(2026, 3, 18), 30.0)
    assert lake_bar_quotes(world.lake, ["UP.US"], IN_WINDOW)["UP.US"].reference == 50.0
    # a bar of the morning itself is fresher than yesterday's close
    _add_bar(world, Interval.MIN_1, IN_WINDOW.replace(hour=9, minute=0, tzinfo=None), 60.0)
    assert lake_bar_quotes(world.lake, ["UP.US"], IN_WINDOW)["UP.US"].reference == 60.0


def test_a_broker_quote_wins_over_the_lake(world):
    moved = {"UP.US": _decision(world) * 1.10}
    [pf] = _submit(world, quotes=moved).portfolios
    assert pf.sent == 0 and pf.gap_held
    assert _audit_rows(world) == []


def test_without_the_lake_the_ticket_waits_as_before(world):
    [pf] = _submit(world, lake=False).portfolios
    assert (pf.sent, pf.held) == (0, 1)


def test_a_lake_that_cannot_open_holds_the_ticket_and_never_raises(world):
    def broken():
        raise OSError("lake held by another process")

    read = lake_quote_reader(broken)
    assert read(["UP.US"], IN_WINDOW) == {}

    def open_broker(portfolio_id: str):
        account = PortfolioRepository(world.state).get(Scope.service("t"), portfolio_id)
        return world.traders(account)

    result = submit_tickets(world.state, open_broker, clock=FakeClock(IN_WINDOW), risk=BAND,
                            lake_quotes=read)  # fmt: skip
    assert result.portfolios[0].held == 1
    assert list_tickets(world.state, portfolio_ids=[world.live])[0].status == "approved"


def test_the_stage_gate_warns_after_a_check_from_stored_prices(world):
    assert preopen_from_lake_check(world.state, world.live) is None
    _submit(world)
    check = preopen_from_lake_check(world.state, world.live)
    assert check is not None
    assert (check.name, check.passed, check.value) == ("preopen_quotes", None, 1)
    assert "no pre-open quotes" in check.detail
    report = gate_report(world.state, world.live,
                         clock=FakeClock(datetime(2026, 3, 18, 14, tzinfo=UTC)))  # fmt: skip
    assert "preopen_quotes" in [c.name for c in report.checks]


def test_a_name_that_stopped_trading_overnight_is_not_bought(world):
    """REQ-LEAD-BRK-14: the run decided to buy it, then it was delisted."""
    asked = []

    def gone(tickers, at):
        asked.append((list(tickers), at))
        return {"UP.US": "UP.US was taken over and no longer trades"}

    def open_broker(portfolio_id: str):
        account = PortfolioRepository(world.state).get(Scope.service("t"), portfolio_id)
        return world.traders(account)

    [pf] = submit_tickets(
        world.state, open_broker, clock=FakeClock(IN_WINDOW), risk=BAND,
        lake_quotes=_reader(world), not_trading=gone,
    ).portfolios  # fmt: skip
    assert pf.sent == 0 and pf.gap_held and world.book.orders == {}
    assert asked == [(["UP.US"], IN_WINDOW)]
    [alert] = world.state.sql(
        "SELECT body FROM notification_outbox WHERE dedupe_key LIKE 'preopen_gap:%'"
    )
    assert "no longer trades" in alert["body"]
