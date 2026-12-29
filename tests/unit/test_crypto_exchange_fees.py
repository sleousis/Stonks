"""Crypto exchange fees in backtests (REQ-LEAD-COIN-1).

A crypto backtest charges the maker, taker and minimum fees of the chosen
exchange, the Interactive Brokers minimum of USD 1.75 capped at 1% of the
trade, and with no exchange chosen the highest first-tier taker fee among
the planned routes (80 basis points, Kraken)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from stonks.backtest.commissions import CommissionSettings, CryptoExchangeChoice
from stonks.backtest.costs import AssetClassCosts, CostModelSettings, Trade
from stonks.backtest.crypto_fees import (
    exchange_fees,
    exchange_names,
    highest_planned_taker_bps,
)

ROOT = Path(__file__).resolve().parents[2]


def _buy(quantity: float, price: float) -> Trade:
    return Trade(
        ticker="BTC-USD.CC", side="buy", quantity=quantity, price=price, asset_class="crypto"
    )


def _fee(settings: CostModelSettings, trade: Trade) -> float:
    return settings.build().cost(trade).fee


def test_registry_has_the_planned_routes_with_their_first_tier_fees():
    assert {"kraken", "bitvavo_eur", "bitvavo_usdc", "ibkr_crypto"} <= set(exchange_names())
    kraken = exchange_fees("kraken")
    assert (kraken.taker_bps, kraken.maker_bps, kraken.minimum) == (80.0, 40.0, 0.0)
    assert exchange_fees("bitvavo_eur").taker_bps == 25.0
    assert exchange_fees("bitvavo_usdc").taker_bps == 5.0
    ibkr = exchange_fees("ibkr_crypto")
    assert (ibkr.taker_bps, ibkr.minimum, ibkr.max_fraction) == (18.0, 1.75, 0.01)
    for name in exchange_names():
        fees = exchange_fees(name)
        assert fees.source and fees.checked, name


def test_unknown_exchange_is_refused():
    with pytest.raises(KeyError):
        exchange_fees("nowhere")
    with pytest.raises(ValidationError):
        CryptoExchangeChoice(exchange="nowhere")


def test_highest_planned_taker_is_kraken_80_bps():
    assert highest_planned_taker_bps() == 80.0


def test_shipped_default_and_realistic_charge_the_highest_taker():
    # With no exchange chosen a crypto test pays the highest first-tier
    # taker fee, so a low guess never makes a losing idea look good.
    shipped = tomllib.loads((ROOT / "config" / "default.toml").read_text(encoding="utf-8"))
    crypto = shipped["backtest"]["costs"]["asset_classes"]["crypto"]
    assert crypto["fee_bps"] == highest_planned_taker_bps()
    realistic = CostModelSettings.realistic().for_asset_class("crypto")
    assert realistic.fee_bps == highest_planned_taker_bps()
    fee = _fee(CostModelSettings(asset_classes={"crypto": realistic}), _buy(1.0, 10_000.0))
    fill = 10_000.0 * (1 + realistic.half_spread_bps / 10_000.0)
    assert fee == pytest.approx(fill * 0.008)


def _exchange(name: str | None, liquidity: str = "taker") -> CostModelSettings:
    # On a zero-cost base, so the figures are the exchange fee alone.
    return CostModelSettings.for_crypto_exchange(
        name,
        liquidity=liquidity,  # type: ignore[arg-type]
        base=CostModelSettings(),
    )


def test_kraken_taker_and_maker():
    trade = _buy(0.5, 20_000.0)  # 10,000 of value, no spread in this model
    assert _fee(_exchange("kraken"), trade) == pytest.approx(80.0)
    assert _fee(_exchange("kraken", "maker"), trade) == pytest.approx(40.0)


def test_no_exchange_chosen_charges_the_highest_taker_through_the_schedule():
    trade = _buy(1.0, 1_000.0)
    assert _fee(_exchange(None), trade) == pytest.approx(8.0)


def test_ibkr_minimum_of_1_75_capped_at_one_percent():
    # 0.18% of 500 is 0.90: the minimum of 1.75 applies.
    assert _fee(_exchange("ibkr_crypto"), _buy(1.0, 500.0)) == pytest.approx(1.75)
    # 0.18% of 100 is 0.18 and the minimum 1.75 is above 1% of 100: the cap wins.
    assert _fee(_exchange("ibkr_crypto"), _buy(1.0, 100.0)) == pytest.approx(1.0)
    # 0.18% of 10,000 is 18, above the minimum.
    assert _fee(_exchange("ibkr_crypto"), _buy(1.0, 10_000.0)) == pytest.approx(18.0)


def test_fee_is_non_decreasing_in_quantity():
    model = _exchange("ibkr_crypto").build()
    fees = [model.cost(_buy(q, 100.0)).fee for q in (0.1, 0.5, 1, 2, 5, 10, 50, 100)]
    assert fees == sorted(fees)


def test_choice_keeps_spread_and_drops_the_flat_bps():
    settings = CostModelSettings.for_crypto_exchange("bitvavo_eur")
    crypto = settings.for_asset_class("crypto")
    assert crypto.fee_bps == 0.0
    assert crypto.commission == "crypto_exchange"
    assert (
        crypto.half_spread_bps
        == CostModelSettings.realistic().for_asset_class("crypto").half_spread_bps
    )
    # equities are untouched
    assert settings.for_asset_class("equity") == CostModelSettings.realistic().for_asset_class(
        "equity"
    )


def test_cost_stress_scales_the_exchange_fee():
    trade = _buy(1.0, 10_000.0)
    base = _exchange("kraken")
    assert _fee(base.scaled(2.0), trade) == pytest.approx(2 * _fee(base, trade))


def test_one_way_cost_includes_the_exchange_fee():
    settings = CostModelSettings.for_crypto_exchange("kraken")
    half = settings.for_asset_class("crypto").half_spread_bps
    assert settings.one_way_cost_bps("crypto") == pytest.approx(half + 80.0)
    maker = CostModelSettings.for_crypto_exchange("kraken", liquidity="maker")
    assert maker.one_way_cost_bps("crypto") == pytest.approx(half + 40.0)
    ibkr = CostModelSettings.for_crypto_exchange("ibkr_crypto")
    # A 500 trade pays the 1.75 minimum: 35 bps.
    assert ibkr.one_way_cost_bps("crypto", notional=500.0) == pytest.approx(half + 35.0)
    assert ibkr.one_way_cost_bps("crypto") == pytest.approx(half + 18.0)


def test_choice_reads_from_toml_settings():
    settings = CommissionSettings.model_validate(
        {"crypto": {"exchange": "kraken", "liquidity": "maker"}}
    )
    assert settings.crypto.exchange == "kraken"
    assert settings.crypto.liquidity == "maker"
    costs = CostModelSettings(
        asset_classes={"crypto": AssetClassCosts(commission="crypto_exchange")},
        commissions=settings,
    )
    assert _fee(costs, _buy(1.0, 10_000.0)) == pytest.approx(40.0)


def test_a_route_replaces_the_least_fee_of_the_class_it_takes_over():
    """A base with no crypto class falls back to ``default``, which holds a
    least fee. The route has its own minimum, so only one is charged."""
    base = CostModelSettings(default=AssetClassCosts(fee_bps=0.5, fee_min=1.0))
    settings = CostModelSettings.for_crypto_exchange("ibkr_crypto", base=base)
    assert settings.build().cost(_buy(1.0, 500.0)).fee == pytest.approx(1.75)
