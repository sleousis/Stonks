"""Money a plan added to a followed strategy is invested, not held back by
the smallest-change rule or the no-trade band (REQ-LEAD-BUY-2)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.core.types import Portfolio
from stonks.portfolio.orders import orders_from_targets

PRICES = {"A.US": 100.0, "B.US": 100.0}
TARGETS = {"A.US": 0.5, "B.US": 0.5}


def _book() -> Portfolio:
    # 50,000 on target, then a plan adds 200: 0.4% of the book.
    return Portfolio(cash=200.0, positions={"A.US": 250.0, "B.US": 249.0})


def test_without_plan_money_the_small_change_is_skipped():
    assert orders_from_targets(TARGETS, _book(), PRICES, as_of=date(2027, 1, 4)) == []


def test_plan_money_is_invested_toward_the_targets():
    orders = orders_from_targets(TARGETS, _book(), PRICES, as_of=date(2027, 1, 4), plan_cash=200.0)
    assert all(o.side == "buy" for o in orders)
    spent = sum(o.quantity * PRICES[o.ticker] for o in orders)
    assert spent == pytest.approx(200.0)
    by = {o.ticker: o.quantity for o in orders}
    assert by["B.US"] > by.get("A.US", 0.0)  # B is further below its target


def test_plan_money_never_spends_more_than_it_added():
    book = Portfolio(cash=5_000.0, positions={"A.US": 200.0, "B.US": 249.0})
    orders = orders_from_targets(
        TARGETS, book, PRICES, as_of=date(2027, 1, 4), plan_cash=200.0,
        buffer_fraction=0.5, min_trade_weight=0.5,
    )  # fmt: skip
    assert sum(o.quantity * PRICES[o.ticker] for o in orders) == pytest.approx(200.0)


def test_plan_money_is_capped_by_the_cash_there_is():
    book = Portfolio(cash=50.0, positions={"A.US": 250.0, "B.US": 249.0})
    orders = orders_from_targets(TARGETS, book, PRICES, as_of=date(2027, 1, 4), plan_cash=200.0)
    assert sum(o.quantity * PRICES[o.ticker] for o in orders) <= 50.0 + 1e-9


def test_a_followed_strategy_invests_plan_money_through_the_pipeline():
    """The shared pipeline (tick, backtest, engine) passes the plan's money
    on, so 200 into a 50,000 book on a followed strategy is invested."""
    from stonks.portfolio.pipeline import BookInput, ConstructionSettings, MarketView, build_orders

    construction = ConstructionSettings(method="equal_weight_top_n", params={"n": 2})
    market = MarketView(
        as_of=date(2027, 1, 4), prices=PRICES, asset_classes=dict.fromkeys(PRICES, "equity")
    )
    signals = {"s": {"A.US": 0.3, "B.US": 0.2}}
    plain = build_orders(signals, BookInput(portfolio=_book(), construction=construction), market)
    assert plain.orders == []
    with_plan = build_orders(
        signals,
        BookInput(portfolio=_book(), construction=construction, plan_cash=200.0),
        market,
    )
    spent = sum(o.quantity * PRICES[o.ticker] for o in with_plan.orders)
    assert spent == pytest.approx(200.0)
