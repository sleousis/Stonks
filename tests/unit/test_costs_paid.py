"""What a backtest's trades cost and which fee rules priced them."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.backtest.costs import AssetClassCosts, CostModelSettings
from stonks.backtest.costs_paid import CostRules, costs_paid
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Order, Portfolio

DAY = datetime(2026, 1, 5, tzinfo=UTC)


def _broker(rules: CostRules, orders: dict[str, float], classes: dict | None = None):
    model = rules.settings.build() if rules.settings is not None else None
    broker = SimulatedBroker(Portfolio(cash=10_000.0), cost_model=model)
    broker.set_asset_classes(classes or {})
    broker.set_prices(dict.fromkeys(orders, 100.0), DAY)
    for i, (ticker, quantity) in enumerate(orders.items()):
        broker.place_order(Order(client_id=f"o{i}", ticker=ticker, side="buy", quantity=quantity))
    return broker


def test_the_ibkr_schedule_is_named_and_its_fees_are_apart_from_the_spread():
    rules = CostRules("preset", CostModelSettings.ibkr("fixed"), preset="ibkr_fixed")
    paid = costs_paid(_broker(rules, {"A.US": 10.0}), rules, start=10_000.0)
    assert (paid.source, paid.preset) == ("preset", "ibkr_fixed")
    assert paid.schedules == ("ibkr_fixed",)
    assert paid.fees == pytest.approx(1.0, abs=0.001)
    assert paid.spread_and_impact == pytest.approx(10.0 * 100.0 * 2e-4)
    assert paid.total == pytest.approx(paid.fees + paid.spread_and_impact)
    assert paid.share_of_start == pytest.approx(paid.total / 10_000.0)


def test_a_schedule_that_priced_no_trade_is_not_named():
    """The IBKR presets cover shares. Coins pay the typical percentage."""
    rules = CostRules("preset", CostModelSettings.ibkr("tiered"), preset="ibkr_tiered")
    broker = _broker(rules, {"BTC-USD.CC": 1.0}, {"BTC-USD.CC": "crypto"})
    paid = costs_paid(broker, rules, start=10_000.0)
    assert paid.schedules == ()
    assert paid.fees > 0


def test_every_schedule_that_priced_a_trade_is_named_once():
    settings = CostModelSettings(
        default=AssetClassCosts(commission="ibkr_fixed"),
        asset_classes={"bond": AssetClassCosts(commission="ibkr_tiered")},
    )
    rules = CostRules("configured", settings)
    orders = {"A.US": 1.0, "B.US": 1.0, "C.US": 1.0}
    paid = costs_paid(_broker(rules, orders, {"C.US": "bond"}), rules, start=10_000.0)
    assert paid.schedules == ("ibkr_fixed", "ibkr_tiered")


def test_flat_costs_name_no_schedule():
    rules = CostRules("flat", None)
    broker = SimulatedBroker(Portfolio(cash=10_000.0), slippage_bps=10.0, fee_per_trade=2.0)
    broker.set_prices({"A.US": 100.0}, DAY)
    broker.place_order(Order(client_id="o", ticker="A.US", side="buy", quantity=10.0))
    paid = costs_paid(broker, rules, start=10_000.0)
    assert (paid.source, paid.preset, paid.schedules) == ("flat", None, ())
    assert paid.fees == pytest.approx(2.0)
    assert paid.spread_and_impact == pytest.approx(1.0)


def test_a_book_that_traded_nothing_paid_nothing():
    rules = CostRules("preset", CostModelSettings.ibkr("fixed"), preset="ibkr_fixed")
    paid = costs_paid(_broker(rules, {}), rules, start=10_000.0)
    assert (paid.total, paid.share_of_start, paid.schedules) == (0.0, 0.0, ())
