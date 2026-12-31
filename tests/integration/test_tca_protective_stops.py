"""What a protective stop cost is counted from its trigger.

A stop is placed the day after the entry and may wait for weeks. The move
from that day to its trigger is what the market did, not what the trade
cost. Only the fill against the trigger is, or against the open when the
price gapped through it."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.app.value_change import _trades
from stonks.production.execution_quality import quality_groups
from stonks.production.golive import cost_comparison
from stonks.production.intraday_tca import is_intraday_order
from stonks.production.pnl_costs import cost_split
from stonks.production.soak import soak_report
from stonks.production.tca import (
    count_without_decision,
    journal,
    load_order_tca,
    refresh_benchmarks,
    summarize,
)

PF, TICKER = "pf_default", "X.US"
PLACED, HIT = date(2026, 3, 2), date(2026, 3, 19)


def _order(state, cid, side, *, day=PLACED, status="filled", protective=0, stop=None,
           decision=100.0, qty=10.0, expected=None, origin="strategy", **kw):  # fmt: skip
    at = f"{day}T21:00:00+00:00"
    cols = {
        "client_id": cid, "ticker": TICKER, "side": side, "quantity": qty,
        "order_type": "stop" if stop else "market", "status": status, "portfolio_id": PF,
        "created_at": at, "updated_at": at, "decision_price": decision, "decided_at": at,
        "protective": protective, "stop_price": stop, "expected_cost_bps": expected,
        "origin": origin, "strategy_id": "s1", **kw,
    }  # fmt: skip
    state.execute(
        f"INSERT INTO orders ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
        list(cols.values()),
    )


def _fill(state, cid, price, *, day, qty=10.0, fee=0.5, arrival=None):
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id, arrival_price) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [cid, TICKER, qty, price, fee, f"{day}T15:00:00+00:00", PF, arrival],
    )


def _bars(lake, *rows):
    """``(day, open, close)`` each."""
    lake.upsert_prices(
        pd.DataFrame(
            [
                {"ticker": TICKER, "date": d, "open": o, "high": max(o, c), "low": min(o, c),
                 "close": c, "adj_close": c, "volume": 1e6}
                for d, o, c in rows
            ]
        )
    )  # fmt: skip


@pytest.fixture
def ledger(state):
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES ('s1', 'x.Y', '{}', 'active', 'x', 'x')"
    )
    return state


def _stopped_out(state, lake, *, hit_open=94.0, fill=91.9):
    """Ten bought at 100. The stop at 92 is hit 17 days later."""
    _order(state, "in", "buy", expected=5.0)
    _fill(state, "in", 100.0, day=PLACED, arrival=100.0)
    _order(state, "in:stop", "sell", protective=1, stop=92.0)
    _bars(lake, (PLACED, 100, 100), (date(2026, 3, 3), 101, 101), (HIT, hit_open, 91))
    # the daily run before the stop is hit
    refresh_benchmarks(state, lake)
    _fill(state, "in:stop", fill, day=HIT)
    refresh_benchmarks(state, lake)


def _stop(state):
    [row] = [o for o in load_order_tca(state, PF) if o.client_id == "in:stop"]
    return row


def test_a_stop_out_books_the_fall_as_market_and_only_the_slip_as_cost(ledger, lake):
    _stopped_out(ledger, lake)
    row = _stop(ledger)
    s = row.shortfall
    assert (s.decision_price, s.arrival_price) == (92.0, 92.0)
    assert s.impact_cost == pytest.approx(1.0) and s.delay_cost == 0.0
    assert s.is_cost == pytest.approx(1.5)
    assert row.decided_at is not None and row.decided_at.date() == HIT

    # 100 to 91.9 on ten shares and two fees of 0.5: the book lost 82
    split = cost_split(ledger, PF, since=None, value_change=-82.0)
    assert (split.fees, split.slippage) == (pytest.approx(1.0), pytest.approx(1.0))
    assert split.market == pytest.approx(-80.0)


def test_a_gap_through_the_stop_is_the_market_not_the_cost(ledger, lake):
    _stopped_out(ledger, lake, hit_open=85.0, fill=84.9)
    s = _stop(ledger).shortfall
    assert s.arrival_price == 85.0
    assert (s.delay_cost, s.impact_cost) == (pytest.approx(70.0), pytest.approx(1.0))


def test_a_buy_stop_over_a_short_is_the_mirror_image(ledger, lake):
    _order(ledger, "short:stop", "buy", protective=1, stop=108.0)
    _bars(lake, (PLACED, 100, 100), (HIT, 110, 111))
    _fill(ledger, "short:stop", 110.1, day=HIT)
    refresh_benchmarks(ledger, lake)
    [row] = load_order_tca(ledger, PF)
    assert row.shortfall.arrival_price == 110.0
    assert row.shortfall.impact_cost == pytest.approx(1.0)


def test_a_price_in_pence_is_read_in_pounds(ledger, lake):
    lake.con.execute("INSERT INTO instruments (id, currency) VALUES ('X.US', 'GBX')")
    _order(ledger, "in:stop", "sell", protective=1, stop=0.92)
    _bars(lake, (PLACED, 100, 100), (HIT, 85, 84))
    _fill(ledger, "in:stop", 0.849, day=HIT)
    refresh_benchmarks(ledger, lake)
    assert _stop(ledger).shortfall.arrival_price == pytest.approx(0.85)


def test_a_stop_hit_on_the_day_it_was_placed_met_its_trigger(ledger, lake):
    """The open of that day was before the stop."""
    _order(ledger, "in:stop", "sell", protective=1, stop=92.0)
    _bars(lake, (PLACED, 90, 91))
    _fill(ledger, "in:stop", 91.9, day=PLACED)
    refresh_benchmarks(ledger, lake)
    assert _stop(ledger).shortfall.arrival_price == 92.0


def test_a_stop_placed_before_the_open_of_its_day_met_the_open(ledger, lake):
    """The date alone cannot tell: the exchange's own hours do."""
    _order(ledger, "in:stop", "sell", day=HIT, protective=1, stop=92.0,
           created_at=f"{HIT}T08:00:00+00:00")  # fmt: skip
    _bars(lake, (HIT, 85, 84))
    _fill(ledger, "in:stop", 84.9, day=HIT)
    refresh_benchmarks(ledger, lake)
    assert _stop(ledger).shortfall.arrival_price == 85.0


def test_a_stop_priced_the_old_way_reads_right_without_a_rewrite(ledger, lake):
    """Rows from before carry the open after the stop was placed."""
    _order(ledger, "in:stop", "sell", protective=1, stop=92.0, benchmark_price=101.0,
           post_close_price=101.0)  # fmt: skip
    _fill(ledger, "in:stop", 91.9, day=HIT, arrival=101.0)
    assert _stop(ledger).shortfall.impact_cost == pytest.approx(1.0)
    [trade] = _trades(ledger, PF)
    assert trade.arrival == 92.0
    [stored] = ledger.sql("SELECT arrival_price FROM fills")
    assert stored["arrival_price"] == 101.0


def test_a_stop_that_never_fired_costs_nothing(ledger, lake):
    """Cancelled because the position changed, or still waiting."""
    _order(ledger, "a:stop", "sell", protective=1, stop=92.0, status="cancelled")
    _order(ledger, "b:stop", "sell", protective=1, stop=92.0, status="pending")
    _bars(lake, (PLACED, 100, 100), (date(2026, 3, 3), 90, 90))
    refresh_benchmarks(ledger, lake)
    assert load_order_tca(ledger, PF) == []
    assert count_without_decision(ledger, PF) == 0
    entries, _ = journal(ledger, PF)
    assert [e.shortfall.opportunity_cost for e in entries if e.shortfall] == [0.0, 0.0]


def test_a_refused_stop_still_shows_as_refused(ledger):
    _order(ledger, "a:stop", "sell", protective=1, stop=92.0, status="rejected")
    [group] = quality_groups(load_order_tca(ledger, PF), {"a:stop": 1.0})
    assert (group.key, group.rejected) == ("stop", 1)


def test_half_a_stop_filled_leaves_no_opportunity_cost(ledger, lake):
    _order(ledger, "in:stop", "sell", protective=1, stop=92.0, status="cancelled")
    _fill(ledger, "in:stop", 91.9, day=HIT, qty=4.0)
    s = _stop(ledger).shortfall
    assert (s.filled_quantity, s.opportunity_cost) == (4.0, 0.0)


def test_a_stop_counts_in_the_window_it_fired_in(ledger, lake):
    _stopped_out(ledger, lake)
    late = date(2026, 3, 10)
    assert [o.client_id for o in load_order_tca(ledger, PF, since=late)] == ["in:stop"]
    assert [o.client_id for o in load_order_tca(ledger, PF, until=late)] == ["in"]
    assert [g.key for g in summarize(load_order_tca(ledger, PF), "day")] == [
        PLACED.isoformat(),
        HIT.isoformat(),
    ]
    assert cost_split(ledger, PF, since=late, value_change=None).slippage == pytest.approx(1.0)


def test_the_quote_of_the_day_it_was_placed_judges_no_stop(ledger, lake):
    _order(ledger, "in:stop", "sell", protective=1, stop=92.0, arrival_bid=99.9,
           arrival_ask=100.1)  # fmt: skip
    _fill(ledger, "in:stop", 91.9, day=HIT)
    [group] = quality_groups([_stop(ledger)], {"in:stop": 1.0})
    assert group.against_quote == 0
    assert group.improvement_bps == pytest.approx(-0.1 / 92 * 10_000)


def test_the_go_live_and_soak_reports_count_only_the_slip(ledger, lake):
    _stopped_out(ledger, lake)
    # 1.5 on 920 for the stop, 0.5 on 1000 for the entry
    live = cost_comparison(ledger, "s1", PF)["live_is_bps"]
    assert live == pytest.approx(2.0 / 1920 * 10_000)
    slippage = soak_report(ledger, portfolio_id=PF, days=20, end=HIT).slippage
    assert slippage.worst_bps == pytest.approx(0.1 / 92 * 10_000)


def test_a_persons_stop_is_measured_too(ledger, lake):
    """It has no decision price, and its trigger is all that is needed."""
    _order(ledger, "mo_1:stop", "sell", protective=1, stop=92.0, decision=None, origin="manual")
    _fill(ledger, "mo_1:stop", 91.9, day=HIT)
    [row] = load_order_tca(ledger, PF)
    assert row.shortfall.impact_cost == pytest.approx(1.0)
    assert count_without_decision(ledger, PF) == 0
    [entry], _ = journal(ledger, PF)
    assert entry.shortfall is not None and entry.shortfall_missing is None


def test_a_stop_of_the_morning_job_is_no_intraday_trade(ledger):
    """It has no run id, like an order of the intraday engine."""
    _order(ledger, "in:stop", "sell", protective=1, stop=92.0)
    _order(ledger, "engine", "buy")
    rows = {r["client_id"]: is_intraday_order(dict(r)) for r in ledger.sql("SELECT * FROM orders")}
    assert rows == {"in:stop": False, "engine": True}
