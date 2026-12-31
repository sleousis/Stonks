"""REQ-UX-MONEY-8: every order ticket, paper included, shows the estimated
costs and fees from the cost model the book fills through."""

from __future__ import annotations

import pytest

from stonks.backtest.costs import AssetClassCosts, CostModelSettings
from stonks.config import Settings
from stonks.execution.brokers.simulated import SimulatedCosts
from stonks.execution.cost_estimate import OrderCostEstimate, OrderCostEstimator


def test_the_cost_model_gives_spread_and_fees_in_money():
    model = CostModelSettings(default=AssetClassCosts(half_spread_bps=10.0, fee_flat=1.0))
    est = OrderCostEstimator(SimulatedCosts(model=model)).estimate(
        side="buy", quantity=10.0, price=100.0
    )
    assert isinstance(est, OrderCostEstimate)
    # 10 bps of 100 is 0.10 a share, 10 shares.
    assert est.spread_and_impact == pytest.approx(1.0)
    assert est.fees == pytest.approx(1.0)
    assert est.total == pytest.approx(2.0)
    assert est.model == "cost_model"
    assert est.taxes == 0.0


def test_a_sell_costs_the_same_way_round():
    model = CostModelSettings(default=AssetClassCosts(half_spread_bps=10.0))
    est = OrderCostEstimator(SimulatedCosts(model=model)).estimate(
        side="sell", quantity=10.0, price=100.0
    )
    assert est is not None
    assert est.spread_and_impact == pytest.approx(1.0)


def test_the_asset_class_picks_its_own_costs():
    model = CostModelSettings(
        default=AssetClassCosts(),
        asset_classes={"crypto": AssetClassCosts(fee_bps=10.0)},
    )
    estimator = OrderCostEstimator(SimulatedCosts(model=model))
    assert estimator.estimate(side="buy", quantity=1.0, price=1000.0).fees == 0.0  # type: ignore[union-attr]
    crypto = estimator.estimate(side="buy", quantity=1.0, price=1000.0, asset_class="crypto")
    assert crypto is not None
    assert crypto.fees == pytest.approx(1.0)


def test_legacy_flat_costs_estimate_too():
    est = OrderCostEstimator(SimulatedCosts(slippage_bps=5.0, fee_per_trade=1.0)).estimate(
        side="buy", quantity=10.0, price=100.0
    )
    assert est is not None
    assert est.spread_and_impact == pytest.approx(0.5)
    assert est.fees == pytest.approx(1.0)
    assert est.model == "flat"


@pytest.mark.parametrize(("quantity", "price"), [(0.0, 100.0), (10.0, 0.0), (10.0, float("nan"))])
def test_no_estimate_without_a_size_and_a_price(quantity, price):
    estimator = OrderCostEstimator(SimulatedCosts(model=CostModelSettings.realistic()))
    assert estimator.estimate(side="buy", quantity=quantity, price=price) is None


def test_from_settings_uses_the_books_cost_model():
    settings = Settings(backtest={"costs": {"default": {"fee_flat": 2.0}}})
    est = OrderCostEstimator.from_settings(settings).estimate(side="buy", quantity=1.0, price=10.0)
    assert est is not None
    assert est.fees == pytest.approx(2.0)
