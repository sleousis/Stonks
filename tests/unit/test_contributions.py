"""New money into a fixed mix (REQ-LEAD-BUY-1, -2, -4, REQ-LEAD-COST-2).

A contribution buys the tickers furthest below their target first and
sells nothing. Whole shares leave money over, which is carried to the next
date. When buying every ticker would cost more than the trader's limit,
fewer tickers are bought."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stonks.backtest.costs import FixedCostModel
from stonks.portfolio.contributions import (
    PlanLedger,
    allocate_contribution,
    distance_to_target,
)
from stonks.portfolio.lots import LotSettings

WHOLE = LotSettings(profile="whole_shares").rule()
FRACTIONS = LotSettings(profile="fractional").rule()


def test_buys_the_ticker_furthest_below_target_first_and_sells_nothing():
    plan = allocate_contribution(
        1_000.0,
        targets={"A.US": 0.5, "B.US": 0.5},
        positions={"A.US": 40.0, "B.US": 0.0},  # A is 4,000, B nothing
        prices={"A.US": 100.0, "B.US": 100.0},
        lots=FRACTIONS,
    )
    assert [line.ticker for line in plan.lines] == ["B.US"]
    assert plan.lines[0].quantity == pytest.approx(10.0)
    assert all(line.quantity > 0 for line in plan.lines)
    assert plan.carried == pytest.approx(0.0)


def test_money_is_spread_to_close_the_largest_gaps_evenly():
    plan = allocate_contribution(
        300.0,
        targets={"A.US": 1 / 3, "B.US": 1 / 3, "C.US": 1 / 3},
        positions={"A.US": 1.0, "B.US": 2.0, "C.US": 4.0},
        prices={"A.US": 100.0, "B.US": 100.0, "C.US": 100.0},
        lots=FRACTIONS,
    )
    bought = {line.ticker: line.amount for line in plan.lines}
    # value after 1,000: target 333.33 each. A is 233 below, B 133, C over.
    assert set(bought) == {"A.US", "B.US"}
    assert bought["A.US"] == pytest.approx(200.0)
    assert bought["B.US"] == pytest.approx(100.0)


def test_whole_shares_carry_the_rest_to_the_next_date():
    plan = allocate_contribution(
        200.0,
        targets={"A.US": 1.0},
        positions={},
        prices={"A.US": 30.0},
        lots=WHOLE,
    )
    (line,) = plan.lines
    assert line.quantity == 6.0
    assert plan.carried == pytest.approx(20.0)
    assert plan.invested + plan.fees + plan.carried == pytest.approx(200.0)


def test_carry_in_is_spent_with_the_new_money():
    plan = allocate_contribution(
        200.0, carry=20.0, targets={"A.US": 1.0}, positions={}, prices={"A.US": 30.0}, lots=WHOLE
    )
    assert plan.budget == pytest.approx(220.0)
    assert plan.lines[0].quantity == 7.0
    assert plan.carried == pytest.approx(10.0)


def test_one_share_dearer_than_the_money_is_carried_with_a_reason():
    plan = allocate_contribution(
        200.0, targets={"A.US": 1.0}, positions={}, prices={"A.US": 500.0}, lots=WHOLE
    )
    assert plan.lines == ()
    assert plan.carried == pytest.approx(200.0)
    assert plan.skipped[0].ticker == "A.US" and plan.skipped[0].reason == "below_one_share"
    assert plan.reason


def test_an_unpriced_ticker_is_skipped_with_a_reason():
    plan = allocate_contribution(
        200.0,
        targets={"A.US": 0.5, "B.US": 0.5},
        positions={},
        prices={"A.US": 10.0},
        lots=FRACTIONS,
    )
    assert {s.ticker: s.reason for s in plan.skipped} == {"B.US": "no_price"}
    assert [line.ticker for line in plan.lines] == ["A.US"]


def test_small_money_into_a_big_book_is_invested_not_blocked():
    """REQ-LEAD-BUY-2: 200 into 50,000 is 0.4%, below the smallest-change
    rule of 0.5%, and the plan still invests it."""
    plan = allocate_contribution(
        200.0,
        targets={"A.US": 0.5, "B.US": 0.5},
        positions={"A.US": 250.0, "B.US": 249.0},  # 25,000 and 24,900
        prices={"A.US": 100.0, "B.US": 100.0},
        other_cash=100.0,
        lots=FRACTIONS,
    )
    assert plan.invested == pytest.approx(200.0)
    assert plan.carried == pytest.approx(0.0)


def test_cost_limit_buys_fewer_tickers_furthest_below_first():
    """REQ-LEAD-COST-2: 200 euro over five tickers with a 1.25 euro minimum
    fee. Five orders would cost 6.25 (3.1%). The plan stays at or under 1%."""
    tickers = [f"T{i}.US" for i in range(5)]
    plan = allocate_contribution(
        200.0,
        targets=dict.fromkeys(tickers, 0.2),
        positions={"T0.US": 10.0, "T1.US": 8.0, "T2.US": 6.0, "T3.US": 4.0, "T4.US": 2.0},
        prices=dict.fromkeys(tickers, 10.0),
        lots=FRACTIONS,
        cost_model=FixedCostModel(fee_per_trade=1.25),
        max_cost_share=0.01,
    )
    assert plan.fees <= 0.01 * 200.0 + 1e-9
    assert [line.ticker for line in plan.lines] == ["T4.US"]  # the furthest below
    assert {s.reason for s in plan.skipped} == {"cost_limit"}
    assert plan.invested + plan.fees + plan.carried == pytest.approx(200.0)


def test_a_fee_above_the_limit_on_one_order_carries_everything():
    plan = allocate_contribution(
        50.0,
        targets={"A.US": 1.0},
        positions={},
        prices={"A.US": 10.0},
        lots=FRACTIONS,
        cost_model=FixedCostModel(fee_per_trade=1.25),
        max_cost_share=0.01,
    )
    assert plan.lines == () and plan.carried == pytest.approx(50.0)
    assert plan.skipped[0].reason == "cost_limit"


def test_orders_are_buys_with_stable_client_ids():
    plan = allocate_contribution(
        100.0, targets={"A.US": 1.0}, positions={}, prices={"A.US": 10.0}, lots=WHOLE
    )
    (order,) = plan.orders(as_of=date(2027, 1, 4), strategy_id="plan-1")
    assert order.side == "buy" and order.quantity == 10.0
    assert order.client_id == plan.orders(as_of=date(2027, 1, 4), strategy_id="plan-1")[0].client_id


def test_bad_targets_are_refused():
    with pytest.raises(ValueError):
        allocate_contribution(100.0, targets={"A.US": -0.1}, positions={}, prices={"A.US": 1.0})
    with pytest.raises(ValueError):
        allocate_contribution(
            100.0, targets={"A.US": 0.8, "B.US": 0.8}, positions={}, prices={"A.US": 1.0}
        )
    with pytest.raises(ValueError):
        allocate_contribution(-1.0, targets={"A.US": 1.0}, positions={}, prices={"A.US": 1.0})


# ---- the ledger adds up to the cent (REQ-LEAD-BUY-4) -----------------------------------


def test_ledger_adds_up_to_the_cent_over_many_dates():
    ledger = PlanLedger()
    carry = 0.0
    for month in range(1, 13):
        plan = allocate_contribution(
            200.0,
            carry=carry,
            targets={"A.US": 0.6, "B.US": 0.4},
            positions=ledger.positions(),
            prices={"A.US": 33.33 + month, "B.US": 71.17 - month},
            lots=WHOLE,
            cost_model=FixedCostModel(fee_per_trade=0.37),
            max_cost_share=0.01,
        )
        entry = ledger.record(date(2027, month, 1), 200.0, plan.fills())
        carry = float(entry.carried_out)
    totals = ledger.totals()
    assert totals.deposited == Decimal("2400.00")
    assert totals.deposited == totals.invested + totals.fees + totals.carried
    assert totals.carried == ledger.entries[-1].carried_out


def test_ledger_records_a_fill_dearer_than_planned_as_negative_carry():
    ledger = PlanLedger()
    entry = ledger.record(date(2027, 1, 1), 100.0, [("A.US", 1.0, 100.50, 0.0)])
    assert entry.carried_out == Decimal("-0.50")
    totals = ledger.totals()
    assert totals.deposited == totals.invested + totals.fees + totals.carried


# ---- property: never further from the target than cash (REQ-LEAD-BUY-1) ----------------

_TICKERS = ["A.US", "B.US", "C.US", "D.US", "E.US"]


@st.composite
def _books(draw):
    n = draw(st.integers(min_value=1, max_value=5))
    tickers = _TICKERS[:n]
    raw = [draw(st.floats(min_value=0.01, max_value=1.0)) for _ in tickers]
    total = sum(raw) * draw(st.sampled_from([1.0, 1.0, 1.25]))
    targets = {t: w / total for t, w in zip(tickers, raw, strict=True)}
    prices = {t: draw(st.floats(min_value=0.5, max_value=2_000.0)) for t in tickers}
    positions = {t: draw(st.floats(min_value=0.0, max_value=500.0)) for t in tickers}
    return {
        "amount": draw(st.floats(min_value=0.0, max_value=20_000.0)),
        "carry": draw(st.floats(min_value=0.0, max_value=500.0)),
        "targets": targets,
        "positions": positions,
        "prices": prices,
        "other_cash": draw(st.floats(min_value=0.0, max_value=5_000.0)),
        "lots": draw(st.sampled_from([WHOLE, FRACTIONS])),
        "cost_model": FixedCostModel(
            slippage_bps=draw(st.sampled_from([0.0, 5.0, 50.0])),
            fee_per_trade=draw(st.sampled_from([0.0, 1.0, 1.25, 5.0])),
        ),
        "max_cost_share": draw(st.sampled_from([0.005, 0.01, 0.05])),
    }


@settings(max_examples=300, deadline=None)
@given(_books())
def test_no_contribution_ends_further_from_target_than_cash(book):
    plan = allocate_contribution(**book)
    prices, targets = book["prices"], book["targets"]
    cash_before = book["other_cash"] + plan.budget
    in_cash = distance_to_target(book["positions"], cash_before, prices, targets)
    after = dict(book["positions"])
    for line in plan.lines:
        assert line.quantity > 0  # buys only, nothing sold
        after[line.ticker] = after.get(line.ticker, 0.0) + line.quantity
    cash_after = book["other_cash"] + plan.carried
    assert distance_to_target(after, cash_after, prices, targets) <= in_cash + 1e-9
    assert plan.carried >= -1e-6
    assert plan.invested + plan.fees + plan.carried == pytest.approx(plan.budget, abs=1e-6)
    assert plan.fees <= book["max_cost_share"] * plan.budget + 1e-9


def test_the_standing_order_goes_out_three_business_days_before_the_buy():
    from stonks.portfolio.contributions import standing_order_day

    assert standing_order_day(date(2027, 1, 7)) == date(2027, 1, 4)  # Thu -> Mon
    assert standing_order_day(date(2027, 1, 4)) == date(2026, 12, 30)  # Mon -> Wed before
    assert standing_order_day(date(2027, 1, 9)) == date(2027, 1, 6)  # a Saturday buy
