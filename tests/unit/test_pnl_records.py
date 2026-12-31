"""P&L staleness, the cost split and corrections to past days
(REQ-PORT-PNL-13, REQ-PORT-PNL-15, REQ-PORT-PNL-19)."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from stonks.production.pnl import load_corrections, load_pnl, stale_as_of
from stonks.production.pnl_costs import cost_split

PF = "pf_default"


# ---- REQ-PORT-PNL-13: stale after one trading day ---------------------------------


@pytest.mark.parametrize(
    ("day", "today", "stale"),
    [
        (date(2026, 12, 11), date(2026, 12, 11), False),  # same day
        (date(2026, 12, 10), date(2026, 12, 11), False),  # Thursday, read Friday
        (date(2026, 12, 11), date(2026, 12, 14), False),  # Friday, read Monday
        (date(2026, 12, 11), date(2026, 12, 15), True),  # Friday, read Tuesday
        (date(2026, 12, 9), date(2026, 12, 11), True),  # two sessions behind
        (date(2026, 12, 12), date(2026, 12, 14), False),  # a Saturday crypto day
    ],
)
def test_stale_after_more_than_one_trading_day(day, today, stale):
    assert stale_as_of(day, today) is stale


@pytest.mark.parametrize(
    ("tickers", "stale"),
    [
        ([], False),  # judged on the daily run's market
        (["AAPL.US"], False),
        (["SAP.XETRA"], True),  # Frankfurt traded on that Monday
        (["AAPL.US", "SAP.XETRA"], True),
        (["BTC-USD.CC"], True),
    ],
)
def test_an_exchange_holiday_is_no_missed_trading_day(tickers, stale):
    # Friday's price read on the Tuesday after Labor Day
    assert stale_as_of(date(2026, 9, 4), date(2026, 9, 8), tickers) is stale
    assert stale_as_of(date(2026, 9, 4), date(2026, 9, 9), tickers) is True


# ---- REQ-PORT-PNL-19: corrections ---------------------------------------------------


def _snapshot(state, as_of, taken_at, value, *, source="tick", tick_id=None):
    if tick_id is not None:
        state.execute(
            "INSERT OR IGNORE INTO tick_runs (id, started_at, status) VALUES (?, ?, 'ok')",
            [tick_id, taken_at],
        )
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
        " total_value, portfolio_id, source) VALUES (?, ?, ?, ?, '{}', ?, ?, ?)",
        [tick_id, as_of, taken_at, value, value, PF, source],
    )


def test_a_later_snapshot_for_a_past_day_recomputes_and_is_recorded(state):
    _snapshot(state, "2026-12-07", "2026-12-07T21:00:00Z", 100.0, tick_id="t1")
    _snapshot(state, "2026-12-08", "2026-12-08T21:00:00Z", 110.0, tick_id="t2")
    _snapshot(state, "2026-12-09", "2026-12-09T21:00:00Z", 121.0, tick_id="t3")
    # A late fill corrects Tuesday the next day.
    _snapshot(state, "2026-12-08", "2026-12-10T09:00:00Z", 105.0, tick_id="t4")

    rows = {r.day: r for r in load_pnl(state, portfolio_id=PF)}
    assert rows[date(2026, 12, 8)].total_value == 105.0
    assert rows[date(2026, 12, 8)].daily_change == pytest.approx(5.0)
    assert rows[date(2026, 12, 9)].daily_change == pytest.approx(16.0)

    [fix] = load_corrections(state, PF)
    assert fix.day == date(2026, 12, 8)
    assert (fix.previous_value, fix.new_value) == (110.0, 105.0)
    assert fix.change == pytest.approx(-5.0)
    assert fix.source == "tick"
    assert fix.tick_id == "t4"
    assert fix.recorded_at


def test_same_day_reruns_and_equal_values_are_not_corrections(state):
    _snapshot(state, "2026-12-08", "2026-12-08T21:00:00Z", 110.0, tick_id="t1")
    _snapshot(state, "2026-12-08", "2026-12-08T22:00:00Z", 111.0, tick_id="t2")  # same day
    _snapshot(state, "2026-12-08", "2026-12-09T09:00:00Z", 111.0, tick_id="t3")  # same value
    assert load_corrections(state, PF) == []


def test_a_sync_updated_in_place_for_a_past_day_is_recorded(state):
    _snapshot(state, "2026-12-08", "2026-12-08T21:00:00Z", 110.0, source="sync")
    state.execute(
        "UPDATE portfolio_snapshots SET total_value = 120.0, taken_at = '2026-12-09T08:00:00Z'"
        " WHERE as_of = '2026-12-08'"
    )
    [fix] = load_corrections(state, PF)
    assert (fix.previous_value, fix.new_value, fix.source) == (110.0, 120.0, "sync")


def test_corrections_are_append_only(state):
    _snapshot(state, "2026-12-08", "2026-12-08T21:00:00Z", 110.0)
    _snapshot(state, "2026-12-08", "2026-12-09T21:00:00Z", 100.0)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("DELETE FROM pnl_corrections")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("UPDATE pnl_corrections SET new_value = 0")


def test_corrections_since_keeps_the_window(state):
    _snapshot(state, "2026-12-01", "2026-12-01T21:00:00Z", 100.0)
    _snapshot(state, "2026-12-01", "2026-12-02T21:00:00Z", 90.0)
    _snapshot(state, "2026-12-08", "2026-12-08T21:00:00Z", 110.0)
    _snapshot(state, "2026-12-08", "2026-12-09T21:00:00Z", 100.0)
    assert [c.day for c in load_corrections(state, PF, since=date(2026, 12, 5))] == [
        date(2026, 12, 8)
    ]


# ---- REQ-PORT-PNL-15: fees, financing and slippage apart from market P&L -------------


def _order(state, cid, side, qty, decision, fills, *, decided_at="2026-12-08T21:00:00Z"):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, decision_price, decided_at)"
        " VALUES (?, 'AAA.US', ?, ?, 'market', 'filled', ?, ?, ?, ?, ?)",
        [cid, side, qty, decided_at, decided_at, PF, decision, decided_at],
    )
    for q, price, fee, arrival in fills:
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id, arrival_price) VALUES (?, 'AAA.US', ?, ?, ?, ?, ?, ?)",
            [cid, q, price, fee, decided_at, PF, arrival],
        )


def _financing(state, as_of, amount):
    state.execute(
        "INSERT INTO financing_charges (portfolio_id, as_of, ticker, kind, amount, days,"
        " recorded_at) VALUES (?, ?, NULL, 'debit_interest', ?, 1, ?)",
        [PF, as_of, amount, f"{as_of}T21:00:00Z"],
    )


def test_cost_split_separates_fees_financing_and_slippage(state):
    # Buy 10 decided at 100, arrived at 100, filled at 101: 10 of impact, 2 of fees.
    _order(state, "o1", "buy", 10, 100.0, [(10, 101.0, 2.0, 100.0)])
    # Sell 5 decided at 110, arrived 110, filled 109.5: 2.5 of impact, 1 of fees.
    _order(state, "o2", "sell", 5, 110.0, [(5, 109.5, 1.0, 110.0)])
    _financing(state, "2026-12-08", -0.75)

    split = cost_split(state, PF, since=None, value_change=50.0)
    assert split.fees == pytest.approx(3.0)
    assert split.financing == pytest.approx(0.75)
    assert split.slippage == pytest.approx(12.5)
    # Market P&L is the change before any of the three costs.
    assert split.market == pytest.approx(50.0 + 3.0 + 0.75 + 12.5)
    assert split.total == pytest.approx(50.0)


def test_cost_split_keeps_the_window(state):
    _order(state, "o1", "buy", 10, 100.0, [(10, 100.0, 2.0, 100.0)],
           decided_at="2026-11-01T21:00:00Z")  # fmt: skip
    _order(state, "o2", "buy", 10, 100.0, [(10, 100.0, 1.0, 100.0)])
    _financing(state, "2026-11-01", -5.0)
    split = cost_split(state, PF, since=date(2026, 12, 1), value_change=None)
    assert split.fees == pytest.approx(1.0)
    assert split.financing == 0.0
    assert split.market is None


def test_cost_split_of_an_empty_book_is_zero(state):
    split = cost_split(state, PF, since=None, value_change=0.0)
    assert (split.fees, split.financing, split.slippage, split.market) == (0.0, 0.0, 0.0, 0.0)
