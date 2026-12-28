"""Unit tests for the backtest ``CostModel`` seam and its implementations."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from stonks.backtest.costs import (
    AssetClassCostModel,
    AssetClassCosts,
    CostModel,
    CostModelSettings,
    FixedCostModel,
    Trade,
)


def _trade(**kw) -> Trade:
    base = {"ticker": "AAPL.US", "side": "buy", "quantity": 10.0, "price": 100.0}
    base.update(kw)
    return Trade(**base)


# ---- FixedCostModel (the legacy slippage_bps + fee_per_trade behaviour) -----


def test_fixed_model_satisfies_protocol():
    assert isinstance(FixedCostModel(), CostModel)
    assert isinstance(CostModelSettings().build(), AssetClassCostModel)
    assert isinstance(CostModelSettings().build(), CostModel)


def test_fixed_model_is_free_by_default():
    cost = FixedCostModel().cost(_trade())
    assert cost.fill_price == 100.0
    assert cost.fee == 0.0


def test_fixed_model_applies_adverse_slippage_and_flat_fee():
    model = FixedCostModel(slippage_bps=50.0, fee_per_trade=1.5)
    buy = model.cost(_trade(side="buy"))
    sell = model.cost(_trade(side="sell"))
    assert buy.fill_price == pytest.approx(100.5)
    assert sell.fill_price == pytest.approx(99.5)
    assert buy.fee == sell.fee == 1.5


# ---- AssetClassCostModel ----------------------------------------------------


def _settings(**kw) -> CostModelSettings:
    return CostModelSettings(**kw)


def test_per_asset_class_fee_is_flat_plus_bps_of_notional():
    model = _settings(asset_classes={"crypto": AssetClassCosts(fee_flat=1.0, fee_bps=10.0)}).build()
    cost = model.cost(_trade(asset_class="crypto", quantity=10.0, price=100.0))
    assert cost.fill_price == pytest.approx(100.0)
    assert cost.fee == pytest.approx(1.0 + 0.001 * 1_000.0)


def test_a_small_order_pays_the_least_fee():
    model = _settings(default=AssetClassCosts(fee_bps=0.5, fee_min=1.0)).build()
    # 0.5 bps of 1,000 is 0.05, below the least fee of an order
    assert model.cost(_trade(quantity=10.0, price=100.0)).fee == pytest.approx(1.0)
    # 0.5 bps of 100,000 is 5, above it
    assert model.cost(_trade(quantity=1_000.0, price=100.0)).fee == pytest.approx(5.0)


def test_the_least_fee_never_takes_more_than_its_share_of_the_trade():
    model = _settings(default=AssetClassCosts(fee_bps=0.5, fee_min=1.0)).build()
    assert model.cost(_trade(quantity=0.2, price=100.0)).fee == pytest.approx(0.2)  # 1% of 20
    dearer = _settings(default=AssetClassCosts(fee_min=1.0, fee_min_share=0.05)).build()
    assert dearer.cost(_trade(quantity=0.2, price=100.0)).fee == pytest.approx(1.0)


def test_the_least_fee_counts_the_flat_fee_and_the_percentage_together():
    model = _settings(default=AssetClassCosts(fee_flat=0.8, fee_bps=5.0, fee_min=1.0)).build()
    assert model.cost(_trade(quantity=10.0, price=100.0)).fee == pytest.approx(1.3)


def test_no_least_fee_unless_one_is_set():
    model = _settings(default=AssetClassCosts(fee_bps=0.5)).build()
    assert model.cost(_trade(quantity=10.0, price=100.0)).fee == pytest.approx(0.05)


def test_half_spread_is_paid_in_the_adverse_direction():
    model = _settings(default=AssetClassCosts(half_spread_bps=5.0)).build()
    assert model.cost(_trade(side="buy")).fill_price == pytest.approx(100.05)
    assert model.cost(_trade(side="sell")).fill_price == pytest.approx(99.95)


def test_bps_fee_is_charged_on_the_fill_notional():
    model = _settings(default=AssetClassCosts(fee_bps=10.0, half_spread_bps=100.0)).build()
    cost = model.cost(_trade(quantity=10.0, price=100.0))
    assert cost.fee == pytest.approx(0.001 * 10.0 * 101.0)


def test_unknown_asset_class_uses_default_costs():
    model = _settings(
        default=AssetClassCosts(fee_flat=2.0),
        asset_classes={"crypto": AssetClassCosts(fee_flat=9.0)},
    ).build()
    assert model.cost(_trade(asset_class="bond")).fee == pytest.approx(2.0)


def test_sqrt_impact_grows_with_participation():
    model = _settings(impact_bps=100.0).build()
    # participation 1% -> 100 * sqrt(0.01) = 10 bps
    small = model.cost(_trade(quantity=10.0, bar_volume=1_000.0))
    assert small.fill_price == pytest.approx(100.0 * (1 + 10.0 / 10_000))
    # 4x the participation -> 2x the impact
    big = model.cost(_trade(quantity=40.0, bar_volume=1_000.0))
    assert (big.fill_price - 100.0) == pytest.approx(2 * (small.fill_price - 100.0))


def test_impact_adds_to_half_spread_and_is_adverse_for_sells():
    model = _settings(default=AssetClassCosts(half_spread_bps=5.0), impact_bps=100.0).build()
    cost = model.cost(_trade(side="sell", quantity=10.0, bar_volume=1_000.0))
    assert cost.fill_price == pytest.approx(100.0 * (1 - 15.0 / 10_000))


def test_impact_is_capped():
    model = _settings(impact_bps=100.0, max_impact_bps=50.0).build()
    cost = model.cost(_trade(quantity=1_000.0, bar_volume=10.0))  # 100x the bar
    assert cost.fill_price == pytest.approx(100.0 * 1.005)


def test_zero_volume_bar_pays_the_capped_impact():
    model = _settings(impact_bps=100.0, max_impact_bps=50.0).build()
    cost = model.cost(_trade(bar_volume=0.0))
    assert cost.fill_price == pytest.approx(100.0 * 1.005)


def test_unknown_volume_has_no_impact():
    model = _settings(impact_bps=100.0).build()
    assert model.cost(_trade(bar_volume=None)).fill_price == pytest.approx(100.0)


def test_costs_are_nondecreasing_in_quantity():
    model = _settings(
        default=AssetClassCosts(fee_flat=1.0, fee_bps=5.0, half_spread_bps=2.0, fee_min=3.0),
        impact_bps=80.0,
    ).build()
    prev = None
    for q in (0.5, 1.0, 10.0, 100.0, 1_000.0, 10_000.0):
        c = model.cost(_trade(quantity=q, bar_volume=5_000.0))
        if prev is not None:
            assert c.fill_price >= prev.fill_price
            assert c.fee >= prev.fee
        prev = c


# ---- settings validation ----------------------------------------------------


@pytest.mark.parametrize("field", ["fee_flat", "fee_bps", "half_spread_bps", "fee_min"])
def test_asset_class_costs_reject_negatives(field):
    with pytest.raises(ValidationError):
        AssetClassCosts(**{field: -1.0})


def test_settings_reject_negative_impact():
    with pytest.raises(ValidationError):
        CostModelSettings(impact_bps=-1.0)


def test_settings_reject_adverse_bps_that_would_make_sell_prices_non_positive():
    with pytest.raises(ValidationError):
        CostModelSettings(max_impact_bps=10_000.0)
    with pytest.raises(ValidationError):
        CostModelSettings(default=AssetClassCosts(half_spread_bps=6_000.0), max_impact_bps=5_000.0)


def test_realistic_preset_charges_every_asset_class():
    model = CostModelSettings.realistic().build()
    for asset_class in ("equity", "crypto", "commodity", "bond"):
        cost = model.cost(_trade(asset_class=asset_class, bar_volume=1_000_000.0))
        assert cost.fill_price > 100.0 or cost.fee > 0.0
    crypto = model.cost(_trade(asset_class="crypto"))
    equity = model.cost(_trade(asset_class="equity"))
    assert crypto.fee > equity.fee


@pytest.mark.parametrize("asset_class", ["equity", "bond"])
def test_the_typical_costs_charge_a_least_fee_on_shares_and_bonds(asset_class):
    """A 200 order costs 1.00 at a typical broker, not one cent."""
    model = CostModelSettings.realistic().build()
    small = model.cost(_trade(asset_class=asset_class, quantity=2.0, price=100.0))
    assert small.fee == pytest.approx(1.0)
    tiny = model.cost(_trade(asset_class=asset_class, quantity=0.1, price=100.0))
    assert tiny.fee == pytest.approx(0.01 * tiny.fill_price * 0.1)


def test_the_typical_costs_leave_crypto_fees_a_percentage():
    crypto = CostModelSettings.realistic().build().cost(_trade(asset_class="crypto", quantity=0.1))
    assert crypto.fee == pytest.approx(0.008 * crypto.fill_price * 0.1)


def test_ibkr_costs_use_the_schedules_own_minimum_on_shares():
    equity = CostModelSettings.ibkr("tiered").for_asset_class("equity")
    assert equity.fee_min == 0.0
    fee = CostModelSettings.ibkr("fixed").build().cost(_trade(quantity=2.0, price=200.0)).fee
    assert fee == pytest.approx(1.0, abs=0.001)  # once, not twice


def test_one_way_cost_bps_is_half_spread_plus_fee_bps_per_class():
    s = CostModelSettings.realistic()
    assert s.one_way_cost_bps("equity") == pytest.approx(2.5)
    # 5 bps half spread plus Kraken's 80 bps first-tier taker (REQ-LEAD-COIN-1)
    assert s.one_way_cost_bps("crypto") == pytest.approx(85.0)
    # a flat fee needs a notional to count
    assert s.one_way_cost_bps("commodity") == pytest.approx(3.0)
    assert s.one_way_cost_bps("commodity", notional=10_000.0) == pytest.approx(4.0)
    assert CostModelSettings().one_way_cost_bps("bond") == 0.0


def test_one_way_cost_bps_counts_the_least_fee_of_a_known_amount():
    s = CostModelSettings.realistic()
    assert s.one_way_cost_bps("equity", notional=1_000.0) == pytest.approx(2.0 + 10.0)
    assert s.one_way_cost_bps("equity", notional=50.0) == pytest.approx(2.0 + 100.0)
    assert s.one_way_cost_bps("equity", notional=1_000_000.0) == pytest.approx(2.5)


def test_scaled_costs_scale_the_least_fee_and_its_cap():
    base = CostModelSettings.realistic()
    double = base.scaled(2.0)
    for quantity in (0.1, 2.0, 5_000.0):
        trade = _trade(quantity=quantity, price=100.0)
        fee = base.build().cost(trade).fee
        assert double.build().cost(trade).fee == pytest.approx(2.0 * fee, rel=1e-3)


def test_a_least_fee_alone_is_a_cost():
    assert not CostModelSettings(default=AssetClassCosts(fee_min=1.0)).charges_nothing()


def test_settings_stored_before_the_least_fee_still_cost_the_same():
    """A stored lab run is scored again with the costs its manifest holds."""
    old = CostModelSettings.model_validate(
        {"asset_classes": {"equity": {"fee_bps": 0.5, "half_spread_bps": 2.0}}}
    )
    fee = old.build().cost(_trade(quantity=10.0, price=100.0)).fee
    assert fee == pytest.approx(0.5e-4 * 1_000.2)
