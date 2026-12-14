"""The daily tick when the price source is gone (REQ-DATA-LOSS-2, -4): a
real-money book opens nothing and can close, paper goes on, and a position
no source prices stops its own book only."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd
import pytest

import tests.integration.test_tick_modes as modes
from stonks.core.interval import Interval
from stonks.production.halts import list_halts
from stonks.production.live.stages import (
    change_stage,
    get_stage,
    next_stage,
    trades_real_money,
)
from stonks.production.pnl import old_price_day
from stonks.production.price_loss import VENDOR_ACTOR

DAY1, DAY2 = modes.DAY1, modes.DAY2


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
    stage = get_stage(w.state, w.live)
    while not trades_real_money(stage):
        above = next_stage(stage)
        assert above is not None
        gate = {"passed": True, "target": above}
        change_stage(w.state, w.live, above, actor="t", reason="test", gate_report=gate)
        stage = above
    yield w
    w.state.close()


def _wrote(lake, ticker, last, source, days=3):
    """``source`` writes the ``days`` bars up to ``last`` again, as stored."""
    stamps = [d.date() for d in pd.bdate_range(end=last, periods=days)]
    bars = lake.sql(
        "SELECT ticker, timestamp, open, high, low, close, adj_close, volume FROM bars"
        " WHERE ticker = ? AND interval = '1d' AND CAST(timestamp AS DATE) = ANY(?)",
        [ticker, stamps],
    )
    lake.upsert_bars(bars, Interval.DAY_1, source=source)


def _book(result, portfolio_id):
    [book] = [r for r in result.portfolios if r.portfolio_id == portfolio_id]
    return book


def test_real_money_opens_nothing_while_eodhd_is_gone_and_paper_goes_on(world):
    for ticker in modes.UNIVERSE:
        _wrote(world.lake, ticker, date(2026, 3, 10), "eodhd")
    world.tick(DAY1)
    assert world.orders(world.live) == [] and world.book.orders == {}
    [halt] = [h for h in list_halts(world.state, on=DAY1) if h.tripped_by == VENDOR_ACTOR]
    assert (halt.portfolio_id, halt.halt) == (world.live, "buys")
    assert "EODHD" in halt.reason
    [paper] = world.orders(world.sim)
    assert paper["status"] == "filled"

    for ticker in modes.UNIVERSE:  # the vendor is back
        _wrote(world.lake, ticker, DAY2, "eodhd")
    world.tick(DAY2)
    assert not [h for h in list_halts(world.state, on=DAY2) if h.tripped_by == VENDOR_ACTOR]
    [order] = world.orders(world.live)
    assert (order["ticker"], order["side"]) == ("UP.US", "buy")


def test_a_fallback_bar_never_opens_real_money(world):
    for ticker in modes.UNIVERSE:
        _wrote(world.lake, ticker, DAY1, "eodhd")
    _wrote(world.lake, "UP.US", DAY1, "yahoo", days=1)
    result = world.tick(DAY1)
    assert world.orders(world.live) == []
    assert _book(result, world.live).summary["fallback_buys_dropped"] == ["UP.US"]
    assert not list_halts(world.state, on=DAY1)  # the source is there for the market
    assert len(world.orders(world.sim)) == 1  # paper trades on it


def test_a_dry_run_opens_no_halt(world):
    _wrote(world.lake, "UP.US", date(2026, 3, 10), "eodhd")
    world.tick(DAY1, dry_run=True)
    assert not list_halts(world.state, on=DAY1)


def test_a_position_without_a_fresh_price_stops_new_positions_in_its_book(world):
    world.tick(DAY1)
    [first] = world.orders(world.sim)
    assert first["ticker"] == "UP.US"
    # UP.US stops for good; Alice follows a second strategy on a fresh ticker
    world.lake.con.execute("DELETE FROM bars WHERE ticker = 'UP.US' AND timestamp > '2026-03-17'")
    world.subs.subscribe(
        world.alice, strategy_id="bh_flat", mode=modes.Mode.PAPER, portfolio_id=world.sim
    )
    later = date(2026, 3, 31)
    result = world.tick(later)
    assert [o["ticker"] for o in world.orders(world.sim)] == ["UP.US"]
    book = _book(result, world.sim)
    assert "UP.US" in str(book.summary) and "2026-03-17" in str(book.summary)
    # Bob's paper book holds DOWN.US, which still has prices: nothing stops it
    day = old_price_day(world.state, world.sim, datetime(2026, 4, 1, 12, tzinfo=UTC))
    assert day == date(2026, 3, 17)


def test_a_position_at_its_last_price_can_still_be_closed(world):
    world.tick(DAY1)
    world.lake.con.execute("DELETE FROM bars WHERE ticker = 'UP.US' AND timestamp > '2026-03-17'")
    world.registry.set_status("bh_up", "retired", reason="test", actor="t", override=True)
    world.tick(date(2026, 3, 31))
    sells = [o for o in world.orders(world.sim) if o["side"] == "sell"]
    assert [o["ticker"] for o in sells] == ["UP.US"]
