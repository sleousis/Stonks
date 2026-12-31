"""The first ten real orders at an exchange with no test account are cut to
its smallest size, and a sell never is (REQ-LEAD-COIN-18, P28)."""

from __future__ import annotations

from stonks.core.types import Order, Portfolio
from stonks.production.live.context import LiveContext
from stonks.production.rules import RiskContext, registered_rules
from stonks.production.rules.first_real_orders import FirstRealOrders
from tests.fixtures.risk_rules import context, policy

BTC, ETH = "BTC-EUR.CC", "ETH-EUR.CC"


def order(ticker=BTC, side="buy", quantity=1.0) -> Order:
    return Order(client_id=f"{ticker}{side}", ticker=ticker, side=side, quantity=quantity)


def ctx(sizes) -> RiskContext:
    return context(
        Portfolio(cash=1_000.0, positions={ETH: 2.0}),
        {BTC: 50_000.0, ETH: 2_000.0},
        policy(),
        live=LiveContext(portfolio_id="pf", first_order_sizes=sizes),
    )


def test_an_opening_order_is_cut_and_a_sell_is_not():
    kept, said = FirstRealOrders().apply(
        [order(), order(ETH, "sell", 2.0)], ctx({BTC: 0.0001, ETH: 0.001})
    )
    assert [(o.ticker, o.quantity) for o in kept] == [(BTC, 0.0001), (ETH, 2.0)]
    assert len(said) == 1 and "smallest size" in said[0].reason


def test_a_smaller_order_stays_as_it_is():
    small = order(quantity=0.00005)
    assert FirstRealOrders().apply([small], ctx({BTC: 0.0001})) == ([small], [])


def test_a_coin_with_no_known_size_opens_nothing():
    kept, said = FirstRealOrders().apply([order(), order(ETH, "sell")], ctx({}))
    assert [o.ticker for o in kept] == [ETH]
    assert "not known" in said[0].reason


def test_it_does_nothing_where_no_order_is_held():
    orders = [order()]
    assert FirstRealOrders().apply(orders, ctx(None)) == (orders, [])


def test_no_setting_turns_it_off():
    (rule,) = [r for r in registered_rules() if r.name == "first_real_orders"]
    assert isinstance(rule, FirstRealOrders)
    assert rule.enabled(policy())
