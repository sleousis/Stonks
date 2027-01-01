"""TO-05: corporate actions are applied by ex-date, exactly once per
portfolio (the ``corporate_action_ledger``), even when the event row lands
in the lake after the ex-date tick, and never before the ex-date bar is in
the lake (the quote would still be in the pre-event basis)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import date

import pandas as pd
import pytest

from stonks.production.pnl import load_corrections, load_pnl
from stonks.production.tick import TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from tests.integration.test_production_tick_corporate_actions import (
    DIVIDEND_EX,
    SPLIT_EX,
    UNIVERSE,
    Holder,
    _register,
)

SETTINGS = TickSettings(universe=UNIVERSE, initial_cash=10_000.0)


def _bars(lake, ticker, start, end, close):
    days = pd.bdate_range(start, end)
    lake.upsert_prices(
        pd.DataFrame(
            {
                "ticker": ticker,
                "date": [d.date() for d in days],
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "adj_close": close,
                "volume": 1_000_000,
            }
        )
    )


def _split(lake, ticker, ex_date, ratio):
    lake.upsert_stock_splits(pd.DataFrame([{"ticker": ticker, "date": ex_date, "ratio": ratio}]))


def _dividend(lake, ticker, ex_date, amount):
    lake.upsert_dividends(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "ex_date": ex_date,
                    "amount": amount,
                    "currency": "USD",
                    "pay_date": None,
                    "record_date": None,
                    "declaration_date": None,
                }
            ]
        )
    )


@pytest.fixture
def env(tmp_path, lake_trending):
    """FLAT.US quotes 25 from the split's ex-date on (post-split), but no
    split or dividend row is in the lake yet."""
    _bars(lake_trending, "FLAT.US", SPLIT_EX, "2026-04-01", 25.0)
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    sid = _register(registry, Holder)
    yield lake_trending, state, registry, sid
    state.close()


def _snapshot(state, as_of: str, positions: dict, cash: float = 0.0) -> None:
    state.execute(
        "INSERT OR IGNORE INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')"
    )
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
        " total_value) VALUES ('t0', ?, 'x', ?, ?, 0)",
        [as_of, cash, json.dumps(positions)],
    )


def _latest(state):
    row = state.sql("SELECT * FROM portfolio_snapshots ORDER BY as_of DESC, id DESC LIMIT 1")[0]
    return json.loads(row["positions_json"]), row["cash"]


def _tick(env, as_of, **kw):
    lake, state, registry, _ = env
    return run_tick(state, lake, registry, SETTINGS, as_of=as_of, **kw)


def _summary(state, tick_id):
    row = state.sql("SELECT summary_json FROM tick_runs WHERE id = ?", [tick_id])[0]
    return json.loads(row["summary_json"])


def test_a_split_that_arrives_after_the_ex_date_tick_is_applied_next_tick(env):
    lake, state, _, _ = env
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    # the 03-19 tick marked the old quantity at the post-split quote: the
    # split row wasn't in the lake yet
    _snapshot(state, "2026-03-19", {"FLAT.US": 10.0})

    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    for as_of in (date(2026, 3, 20), date(2026, 3, 20), date(2026, 3, 23)):
        _tick(env, as_of)
        assert _latest(state)[0] == {"FLAT.US": 20.0}  # applied once, reruns included


def test_a_late_split_scales_only_the_shares_held_before_the_ex_date(env):
    """5 shares bought after the ex-date were bought at post-split prices."""
    lake, state, _, _ = env
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    _snapshot(state, "2026-03-19", {"FLAT.US": 15.0})
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[0] == {"FLAT.US": 25.0}


def test_a_late_split_skips_a_position_sold_and_bought_back_since(env):
    lake, state, _, _ = env
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    _snapshot(state, "2026-03-18", {}, cash=250.0)
    _snapshot(state, "2026-03-19", {"FLAT.US": 4.0}, cash=150.0)
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[0] == {"FLAT.US": 4.0}


def test_a_late_dividend_is_credited_on_the_ex_date_quantity(env):
    lake, state, _, _ = env
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _tick(env, date(2026, 3, 20))
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)  # arrives late

    _tick(env, date(2026, 3, 23))

    positions, cash = _latest(state)
    assert positions == {"FLAT.US": 20.0}
    assert cash == pytest.approx(20 * 0.5)  # per post-split share held on the ex-date


def test_a_dividend_on_a_position_bought_on_the_ex_date_is_not_credited(env):
    lake, state, _, _ = env
    _snapshot(state, "2026-03-17", {}, cash=1_000.0)
    _snapshot(state, DIVIDEND_EX.isoformat(), {"FLAT.US": 10.0}, cash=750.0)
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[1] == pytest.approx(750.0)


def test_a_split_without_its_ex_date_bar_is_deferred_not_applied(env):
    """DOWN.US's last bar is 2026-04-01: a split on 2026-04-06 must wait for
    the 04-06 bar, or the book would double at the pre-split quote."""
    lake, state, _, _ = env
    _snapshot(state, "2026-04-01", {"DOWN.US": 10.0})
    _split(lake, "DOWN.US", date(2026, 4, 6), 2.0)

    result = _tick(env, date(2026, 4, 6))

    assert _latest(state)[0] == {"DOWN.US": 10.0}
    [deferred] = _summary(state, result.tick_id)["deferred_corporate_actions"]
    assert (deferred["ticker"], deferred["kind"], deferred["ex_date"]) == (
        "DOWN.US",
        "split",
        "2026-04-06",
    )

    _bars(lake, "DOWN.US", "2026-04-06", "2026-04-06", 30.0)  # the post-split bar lands
    _tick(env, date(2026, 4, 6))  # rerun of the same day
    assert _latest(state)[0] == {"DOWN.US": 20.0}
    _tick(env, date(2026, 4, 7))
    assert _latest(state)[0] == {"DOWN.US": 20.0}


def test_a_reverse_split_on_a_fractional_holding(env):
    lake, state, _, _ = env
    _snapshot(state, "2026-03-17", {"UP.US": 3.3})
    _split(lake, "UP.US", SPLIT_EX, 0.1)

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[0]["UP.US"] == pytest.approx(0.33)


def test_events_before_the_ledger_started_count_as_applied(env):
    """An upgraded install: events on or before its last snapshot at the
    upgrade were handled by the old rule and must not apply twice."""
    lake, state, _, _ = env
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    state.execute(
        "INSERT INTO corporate_action_ledger_start (portfolio_id, start_as_of)"
        " VALUES ('pf_default', '2026-03-19')"
    )
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[0] == {"FLAT.US": 10.0}


def test_a_working_order_placed_after_the_ex_date_is_not_rescaled(env):
    lake, state, _, sid = env
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    for client_id, qty in (("2026-03-17:x:FLAT.US:buy", 4), ("2026-03-19:x:FLAT.US:buy", 6)):
        state.execute(
            "INSERT INTO orders (client_id, tick_id, strategy_id, ticker, side, quantity,"
            " order_type, limit_price, status, created_at, updated_at)"
            " VALUES (?, 't0', ?, 'FLAT.US', 'buy', ?, 'limit', 50, 'pending', 'x', 'x')",
            [client_id, sid, qty],
        )
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)

    _tick(env, date(2026, 3, 20))

    rows = {
        r["client_id"]: r["quantity"]
        for r in state.sql("SELECT client_id, quantity FROM orders WHERE status = 'pending'")
    }
    assert rows == {"2026-03-17:x:FLAT.US:buy": 8.0, "2026-03-19:x:FLAT.US:buy": 6.0}


# ---- the first night after a gap ---------------------------------------------------


def _order(state, client_id, qty, created_at, *, protective=0, stop_price=None):
    state.execute(
        "INSERT INTO orders (client_id, tick_id, ticker, side, quantity, order_type,"
        " stop_price, protective, status, created_at, updated_at)"
        " VALUES (?, 't0', 'FLAT.US', 'sell', ?, ?, ?, ?, 'pending', ?, ?)",
        [
            client_id,
            qty,
            "stop" if stop_price else "market",
            stop_price,
            protective,
            created_at,
            created_at,
        ],
    )


def test_a_split_and_a_later_dividend_missed_in_the_same_gap_agree_on_the_shares(env):
    """Neither row was there while the book ran on. The dividend is paid on
    the shares the split made, not on the count the snapshots still show."""
    lake, state, _, _ = env
    for day in ("2026-03-17", "2026-03-18", "2026-03-19"):
        _snapshot(state, day, {"FLAT.US": 10.0})
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)

    _tick(env, date(2026, 3, 20))

    positions, cash = _latest(state)
    assert positions == {"FLAT.US": 20.0}
    assert cash == pytest.approx(20 * 0.5)


def test_two_splits_missed_in_the_same_gap_multiply(env):
    lake, state, _, _ = env
    for day in ("2026-03-17", "2026-03-18", "2026-03-19"):
        _snapshot(state, day, {"FLAT.US": 10.0})
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _split(lake, "FLAT.US", DIVIDEND_EX, 3.0)

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[0] == {"FLAT.US": 60.0}


def _dividend_row(state):
    [row] = state.sql("SELECT * FROM corporate_action_ledger WHERE kind = 'dividend'")
    return row["quantity_before"], row["cash_delta"]


def test_a_dividend_that_arrives_a_night_after_the_split_before_it_counts_the_new_shares(env):
    """The snapshots between the ex-dates still show the old count. The
    ledger says the split was booked after them."""
    lake, state, _, _ = env
    for day in ("2026-03-17", "2026-03-18", "2026-03-19"):
        _snapshot(state, day, {"FLAT.US": 10.0})
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _tick(env, date(2026, 3, 20))
    assert _latest(state) == ({"FLAT.US": 20.0}, 0.0)

    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)
    for _ in range(2):  # a rerun changes nothing
        _tick(env, date(2026, 3, 23))
        assert _latest(state) == ({"FLAT.US": 20.0}, pytest.approx(20 * 0.5))


def test_a_split_that_arrives_a_night_after_a_later_dividend_pays_the_rest_of_it(env):
    """The dividend was paid on the 10 shares known that night. The split
    before it made them 20, so the other 10 get theirs."""
    lake, state, _, _ = env
    for day in ("2026-03-17", "2026-03-18", "2026-03-19"):
        _snapshot(state, day, {"FLAT.US": 10.0})
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)
    _tick(env, date(2026, 3, 20))
    assert _latest(state) == ({"FLAT.US": 10.0}, pytest.approx(10 * 0.5))

    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    for as_of in (date(2026, 3, 23), date(2026, 3, 23), date(2026, 3, 24)):
        _tick(env, as_of)
        assert _latest(state) == ({"FLAT.US": 20.0}, pytest.approx(20 * 0.5))
    assert _dividend_row(state) == (20.0, pytest.approx(20 * 0.5))


def test_a_late_reverse_split_takes_back_what_a_later_dividend_paid_too_much(env):
    lake, state, registry, _ = env
    for day in ("2026-03-17", "2026-03-18", "2026-03-19"):
        _snapshot(state, day, {"FLAT.US": 10.0}, cash=100.0)
    taxed = replace(SETTINGS, dividend_withholding_rate=0.2)
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)
    run_tick(state, lake, registry, taxed, as_of=date(2026, 3, 20))
    assert _latest(state)[1] == pytest.approx(100 + 10 * 0.5 * 0.8)

    _split(lake, "FLAT.US", SPLIT_EX, 0.1)
    run_tick(state, lake, registry, taxed, as_of=date(2026, 3, 23))

    assert _latest(state) == ({"FLAT.US": 1.0}, pytest.approx(100 + 1 * 0.5 * 0.8))


def test_two_splits_that_arrive_on_different_nights_multiply(env):
    lake, state, _, _ = env
    for day in ("2026-03-17", "2026-03-18", "2026-03-19"):
        _snapshot(state, day, {"FLAT.US": 10.0})
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _tick(env, date(2026, 3, 20))
    _split(lake, "FLAT.US", DIVIDEND_EX, 3.0)

    _tick(env, date(2026, 3, 23))

    assert _latest(state)[0] == {"FLAT.US": 60.0}


def test_a_late_dividend_is_recorded_on_the_shares_it_was_paid_on(env):
    """Tax and the journal read the shares and the cash of the row together.
    5 shares bought after the ex-date did not get it."""
    lake, state, _, _ = env
    _snapshot(state, "2026-03-18", {"FLAT.US": 10.0})
    _snapshot(state, "2026-03-19", {"FLAT.US": 15.0})
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)

    _tick(env, date(2026, 3, 20))

    assert _dividend_row(state) == (10.0, pytest.approx(10 * 0.5))


def test_a_late_split_before_one_already_applied_counts_in_todays_shares(env):
    lake, state, _, _ = env
    for day in ("2026-03-17", "2026-03-18"):
        _snapshot(state, day, {"FLAT.US": 10.0})
    _split(lake, "FLAT.US", DIVIDEND_EX, 3.0)
    _tick(env, DIVIDEND_EX)
    assert _latest(state)[0] == {"FLAT.US": 30.0}

    _split(lake, "FLAT.US", SPLIT_EX, 2.0)  # the earlier one arrives last
    _tick(env, date(2026, 3, 20))

    assert _latest(state)[0] == {"FLAT.US": 60.0}


def test_an_old_split_never_touches_an_order_placed_after_it(env):
    """A manual order has no day in its id and a stop carries its entry's
    day, so both are judged by when they were placed. The full history of a
    ticker reaches the lake at once on the first night."""
    lake, state, _, _ = env
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    _snapshot(state, "2026-03-19", {"FLAT.US": 10.0})
    _order(state, "manual:pf_default:old", 5, "2026-03-17T20:00:00+00:00")
    _order(state, "manual:pf_default:new", 5, "2026-03-19T15:00:00+00:00")
    _order(
        state,
        "2026-03-10:x:FLAT.US:buy:stop:2",
        5,
        "2026-03-19T15:00:00+00:00",
        protective=1,
        stop_price=1.0,
    )
    _split(lake, "FLAT.US", date(2014, 6, 9), 7.0)
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)

    _tick(env, date(2026, 3, 20))

    # of any status: this book has no stop policy, so the tick takes the stop down
    rows = {
        r["client_id"]: r["quantity"] for r in state.sql("SELECT client_id, quantity FROM orders")
    }
    assert rows == {
        "manual:pf_default:old": 10.0,
        "manual:pf_default:new": 5.0,
        "2026-03-10:x:FLAT.US:buy:stop:2": 5.0,
    }


def test_shares_bought_in_the_gap_before_the_split_are_split_too(env):
    """The scheduler was down from the 16th to the 20th. The order of the
    16th fills at the open of the 17th, two days of events pass, and the new
    shares went through them like the old ones."""
    lake, state, registry, sid = env
    _snapshot(state, "2026-03-16", {"FLAT.US": 10.0}, cash=1_000.0)
    state.execute(
        "INSERT INTO orders (client_id, tick_id, strategy_id, ticker, side, quantity,"
        " order_type, status, created_at, updated_at, decided_at, portfolio_id)"
        " VALUES ('2026-03-16:x:FLAT.US:buy', 't0', ?, 'FLAT.US', 'buy', 4, 'market',"
        " 'pending', ?, ?, ?, 'pf_default')",
        [sid, *["2026-03-16T21:45:00+00:00"] * 3],
    )
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)

    # as the shipped config fills a paper book
    next_open = replace(SETTINGS, paper_fills="next_open")
    run_tick(state, lake, registry, next_open, as_of=date(2026, 3, 20))

    [fill] = state.sql("SELECT quantity, price FROM fills")
    assert fill["quantity"] == 4.0  # in the shares of the day it filled
    positions, cash = _latest(state)
    assert positions == {"FLAT.US": 28.0}
    fees = state.sql("SELECT SUM(fee) AS fee FROM fills")[0]["fee"] or 0.0
    assert cash == pytest.approx(1_000.0 - 4 * fill["price"] - fees + 28 * 0.5)


def test_a_dividend_quoted_in_pence_is_credited_in_pounds(env):
    lake, state, _, _ = env
    lake.con.execute("UPDATE instruments SET currency = 'GBX' WHERE id = 'FLAT.US'")
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 35.0)
    lake.con.execute("UPDATE dividends SET currency = NULL")

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[1] == pytest.approx(10 * 0.35)


def test_a_dividend_named_in_pounds_is_not_scaled_again(env):
    lake, state, _, _ = env
    lake.con.execute("UPDATE instruments SET currency = 'GBX' WHERE id = 'FLAT.US'")
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.35)
    lake.con.execute("UPDATE dividends SET currency = 'GBP'")

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[1] == pytest.approx(10 * 0.35)


def test_a_dividend_named_in_pence_is_credited_in_pounds_whatever_the_quote_is_in(env):
    lake, state, _, _ = env
    lake.con.execute("UPDATE instruments SET currency = 'GBP' WHERE id = 'FLAT.US'")
    _snapshot(state, "2026-03-17", {"FLAT.US": 10.0})
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 35.0)
    lake.con.execute("UPDATE dividends SET currency = 'GBX'")

    _tick(env, date(2026, 3, 20))

    assert _latest(state)[1] == pytest.approx(10 * 0.35)


def test_a_split_handled_under_another_vendors_date_is_not_applied_again(env):
    """After a switch to another lake the same split may be dated a day
    apart. The book went through it already."""
    lake, state, _, _ = env
    _snapshot(state, "2026-03-16", {"FLAT.US": 10.0})
    _split(lake, "FLAT.US", date(2026, 3, 17), 2.0)
    _tick(env, date(2026, 3, 17))
    assert _latest(state)[0] == {"FLAT.US": 20.0}

    lake.con.execute("DELETE FROM stock_splits")
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _tick(env, SPLIT_EX)

    assert _latest(state)[0] == {"FLAT.US": 20.0}


# ---- model books -------------------------------------------------------------------


@pytest.fixture
def model(env):
    lake, state, registry, _ = env
    return _register(registry, OtherHolder, status="shadow")


class OtherHolder(Holder):
    """A second strategy, so the model book is not the active one's."""


def _model_snapshot(state, sid, as_of, positions, cash=0.0):
    state.execute(
        "INSERT OR IGNORE INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')"
    )
    state.execute(
        "INSERT INTO shadow_portfolio_snapshots"
        " (tick_id, strategy_id, as_of, taken_at, cash, positions_json, total_value)"
        " VALUES ('t0', ?, ?, 'x', ?, ?, 0)",
        [sid, as_of, cash, json.dumps(positions)],
    )


def _model(state, sid):
    row = state.sql(
        "SELECT * FROM shadow_portfolio_snapshots WHERE strategy_id = ?"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        [sid],
    )[0]
    return json.loads(row["positions_json"]), row["cash"], row["total_value"]


def test_a_model_book_gets_a_split_that_arrives_a_day_late(env, model):
    """One failed night at the vendor must not cost the model book the split."""
    lake, state, _, _ = env
    _model_snapshot(state, model, "2026-03-17", {"FLAT.US": 10.0})
    _tick(env, SPLIT_EX)  # the row is not there yet

    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    for as_of in (date(2026, 3, 19), date(2026, 3, 19), date(2026, 3, 20)):
        _tick(env, as_of)
        assert _model(state, model)[0] == {"FLAT.US": 20.0}


def test_a_model_book_counts_events_that_arrive_on_different_nights(env, model):
    """The dividend first, then the split before it, then a dividend between
    the two: each night the book ends as if it had known them on their day."""
    lake, state, _, _ = env
    _bars(lake, "FLAT.US", "2026-03-16", "2026-03-17", 50.0)
    _model_snapshot(state, model, "2026-03-16", {"FLAT.US": 10.0})
    for as_of in (date(2026, 3, 17), SPLIT_EX, DIVIDEND_EX):
        _tick(env, as_of)
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)
    _tick(env, date(2026, 3, 20))
    assert _model(state, model)[:2] == ({"FLAT.US": 10.0}, pytest.approx(10 * 0.5))

    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _tick(env, date(2026, 3, 23))
    assert _model(state, model)[:2] == ({"FLAT.US": 20.0}, pytest.approx(20 * 0.5))

    _dividend(lake, "FLAT.US", SPLIT_EX, 0.25)
    _tick(env, date(2026, 3, 24))
    assert _model(state, model)[:2] == ({"FLAT.US": 20.0}, pytest.approx(20 * 0.75))


def test_a_model_book_waits_for_the_ex_date_bar(env, model):
    """DOWN.US has no bar after 2026-04-01: doubling the shares at the old
    quote would double the book."""
    lake, state, _, _ = env
    _model_snapshot(state, model, "2026-04-01", {"DOWN.US": 10.0})
    _split(lake, "DOWN.US", date(2026, 4, 2), 2.0)

    _tick(env, date(2026, 4, 2))
    assert _model(state, model)[0] == {"DOWN.US": 10.0}
    assert _model(state, model)[2] == pytest.approx(600.0)

    _bars(lake, "DOWN.US", "2026-04-03", "2026-04-03", 30.0)
    _tick(env, date(2026, 4, 3))
    assert _model(state, model)[0] == {"DOWN.US": 20.0}
    assert _model(state, model)[2] == pytest.approx(600.0)


def test_events_a_model_book_already_ran_past_are_not_replayed(env, model):
    """Whether the old rule applied an event before the book's last snapshot
    is not recorded, so nothing at or before it is applied again."""
    lake, state, _, _ = env
    _model_snapshot(state, model, "2026-03-17", {"FLAT.US": 10.0})
    _model_snapshot(state, model, "2026-03-19", {"FLAT.US": 20.0})  # applied back then
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)

    _tick(env, date(2026, 3, 20))

    assert _model(state, model)[:2] == ({"FLAT.US": 20.0}, 0.0)


# ---- the days before it was booked are restated (REQ-PORT-PNL-19) --------------------


def _values(state):
    return {r.day.isoformat(): r.total_value for r in load_pnl(state)}


def _valued(state, as_of: str, positions: dict, cash: float, value: float) -> None:
    _snapshot(state, as_of, positions, cash)
    state.execute("UPDATE portfolio_snapshots SET total_value = ? WHERE as_of = ?", [value, as_of])


def test_a_late_split_restates_the_days_since_its_ex_date(env):
    lake, state, _, _ = env
    _valued(state, "2026-03-17", {"FLAT.US": 10.0}, 0.0, 500.0)
    _valued(state, "2026-03-18", {"FLAT.US": 10.0}, 0.0, 250.0)  # half the shares are missing
    _valued(state, "2026-03-19", {"FLAT.US": 10.0}, 0.0, 250.0)
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)

    for _ in range(2):  # a rerun of the day restates nothing twice
        _tick(env, date(2026, 3, 20))
        assert _values(state) == {
            "2026-03-17": 500.0,
            "2026-03-18": 500.0,
            "2026-03-19": 500.0,
            "2026-03-20": 500.0,
        }

    # _valued itself writes corrections with no cause
    fixes = [f for f in load_corrections(state, "pf_default") if f.cause]
    assert [(f.day.isoformat(), f.previous_value, f.new_value) for f in fixes] == [
        ("2026-03-18", 250.0, 500.0),
        ("2026-03-19", 250.0, 500.0),
    ]
    assert {(f.cause, f.ticker, f.event_date) for f in fixes} == {("split", "FLAT.US", SPLIT_EX)}
    assert all(f.source == "tick" and f.tick_id and f.recorded_at for f in fixes)
    # the snapshots the next run reads are as they were written
    rows = state.sql("SELECT total_value FROM portfolio_snapshots WHERE as_of = '2026-03-19'")
    assert [r["total_value"] for r in rows] == [250.0]


def test_a_late_dividend_restates_the_days_by_its_cash(env):
    lake, state, _, _ = env
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _valued(state, "2026-03-17", {"FLAT.US": 10.0}, 0.0, 500.0)
    _tick(env, date(2026, 3, 20))
    before = _values(state)
    assert before["2026-03-20"] == 500.0
    _dividend(lake, "FLAT.US", DIVIDEND_EX, 0.5)  # 20 shares, 10 of cash

    _tick(env, date(2026, 3, 23))

    after = _values(state)
    late = [d for d in before if d >= DIVIDEND_EX.isoformat()]
    assert late
    assert all(after[d] == pytest.approx(before[d] + 10.0) for d in late)
    assert all(after[d] == before[d] for d in before if d < DIVIDEND_EX.isoformat())
    causes = {f.cause for f in load_corrections(state, "pf_default")} - {None}
    assert causes == {"dividend"}


def test_two_late_splits_add_up_to_what_the_book_then_holds(env):
    lake, state, _, _ = env
    _valued(state, "2026-03-17", {"FLAT.US": 10.0}, 0.0, 500.0)
    _valued(state, "2026-03-19", {"FLAT.US": 10.0}, 0.0, 250.0)
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _split(lake, "FLAT.US", date(2026, 3, 19), 3.0)

    _tick(env, date(2026, 3, 20))

    held = _latest(state)[0]["FLAT.US"]
    assert held == 60.0
    assert _values(state)["2026-03-19"] == pytest.approx(held * 25.0)


def test_restatements_are_append_only_and_count_for_their_snapshot(env):
    lake, state, _, _ = env
    _valued(state, "2026-03-17", {"FLAT.US": 10.0}, 0.0, 500.0)
    _valued(state, "2026-03-19", {"FLAT.US": 10.0}, 0.0, 250.0)
    _split(lake, "FLAT.US", SPLIT_EX, 2.0)
    _tick(env, date(2026, 3, 20))
    for sql in ("UPDATE pnl_restatements SET new_value = 0", "DELETE FROM pnl_restatements"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            state.execute(sql)
    # a later snapshot of that day holds the event already: nothing is added to it
    _snapshot(state, "2026-03-19", {"FLAT.US": 20.0})
    assert _values(state)["2026-03-19"] == 0.0
