"""What a backtest's trades cost and which fee rules priced them."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.app.lab_views import BacktestCostsView
from stonks.backtest.costs import AssetClassCosts, CostModelSettings
from stonks.backtest.costs_paid import CostRules, costs_paid
from stonks.backtest.market_taxes import MarketTaxSettings, TaxFacts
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


def _taxed(base: CostModelSettings, **facts: TaxFacts) -> CostRules:
    rules = MarketTaxSettings(
        enabled=True, facts={k.replace("_", "."): v for k, v in facts.items()}
    )
    return CostRules("configured", base.model_copy(update={"market_taxes": rules}))


def test_taxes_are_apart_from_the_fees():
    """REQ-LAB-DATA-22: a market's tax has its own line, with its source."""
    share = TaxFacts(company_country="GB", kind="common_stock")
    rules = _taxed(CostModelSettings.ibkr("fixed"), A_LSE=share, B_LSE=TaxFacts())
    broker = _broker(rules, {"A.LSE": 10.0, "B.LSE": 1.0, "C.US": 1.0})
    broker.place_order(Order(client_id="s", ticker="A.LSE", side="sell", quantity=5.0))
    paid = costs_paid(broker, rules, start=10_000.0)
    (tax,) = paid.taxes
    assert tax.tax.name == "uk_stamp_duty"
    assert tax.amount == pytest.approx(1_000.0 * 0.005, rel=1e-3)
    assert [(r.bps, r.source) for r in tax.rates] == [
        (50.0, "https://www.legislation.gov.uk/ukpga/1996/8/section/194")
    ]
    assert paid.tax_gaps == (("B.LSE", "company_unknown"),)
    charged = sum(f.fee for f in broker.fills)
    assert paid.fees + paid.tax == pytest.approx(charged)
    assert paid.total == pytest.approx(charged + paid.spread_and_impact)
    assert paid.share_of_start == pytest.approx(paid.total / 10_000.0)


def test_a_test_with_no_taxed_share_names_no_tax():
    rules = CostRules("configured", CostModelSettings.realistic())
    paid = costs_paid(_broker(rules, {"A.US": 10.0}), rules, start=10_000.0)
    assert (paid.taxes, paid.tax_gaps, paid.tax) == ((), (), 0.0)


def test_the_view_carries_the_taxes_and_reads_an_old_result():
    share = TaxFacts(company_country="FR", kind=None, values_eur={2026: 5e9})
    rules = _taxed(CostModelSettings.realistic(), A_PA=share)
    paid = costs_paid(_broker(rules, {"A.PA": 10.0}), rules, start=10_000.0)
    view = BacktestCostsView.of(paid, "EUR").model_dump(mode="json")
    assert [(t["name"], t["country"]) for t in view["taxes"]] == [("france_transaction_tax", "FR")]
    assert view["taxes"][0]["rates"][0]["since"] == "2025-04-01"
    assert view["tax_gaps"] == [{"ticker": "A.PA", "reason": "kind_unknown"}]
    del view["taxes"], view["tax_gaps"]
    assert BacktestCostsView.model_validate(view).taxes == []
