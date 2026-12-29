"""REQ-LAB-DATA-21: a backtest, a paper order, a trading run and the cost
shown on an order all charge the same market tax."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.lab import BacktestRequest, LabRunRequest, taxed_lab_costs
from stonks.app.order_costs import order_costs, taxed_costs
from stonks.app.strategies import StrategyRef
from stonks.backtest.costs import CostModelSettings
from stonks.backtest.market_taxes import TaxFacts
from stonks.config import RiskPolicy, Settings
from stonks.core.protocols import SurvivalReport
from stonks.lab.dataset import LabDataset
from stonks.lab.survival.cross_instrument import _with_market_taxes
from stonks.production.live.amount_costs import PaperFill, amount_costs
from stonks.production.manual import ManualBook, ManualOrder, place_manual_order
from stonks.production.settings_builder import build_tick_settings
from stonks.production.tick import run_tick
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
WINDOW = {"start": date(2025, 10, 1), "end": date(2026, 4, 1)}
TAX = 0.004  # the French rate since 2025-04-01


@pytest.fixture
def french(services):
    """UP.US is the New York line of a French company."""
    with services.context.lake() as lake:
        lake.con.execute(
            "UPDATE instruments SET isin = 'FR0000121014', security_type = 'common_stock'"
            " WHERE id = 'UP.US'"
        )
    return services


def _backtest(services, **extra):
    return services.lab.run_backtest(
        BacktestRequest(
            strategy=StrategyRef(class_path=MOMENTUM, params={"lookback_days": 5}),
            universe=["UP.US", "DOWN.US"],
            **WINDOW,
            **extra,
        )
    )


def test_a_backtest_shows_the_tax_on_its_own_line(french):
    result = _backtest(french)
    assert result.costs is not None and result.trade_stats is not None
    (tax,) = result.costs.taxes
    bought = sum(t.qty * t.entry_px for t in result.trades)
    assert (tax.name, tax.country) == ("france_transaction_tax", "FR")
    assert tax.amount == pytest.approx(bought * TAX, rel=1e-6)
    assert [(g.ticker, g.reason) for g in result.costs.tax_gaps] == [("UP.US", "size_unknown")]
    assert result.costs.total == pytest.approx(result.trade_stats.costs_paid)


def test_a_named_preset_spares_the_shares_an_admin_exempted(french):
    settings = Settings(
        backtest={"costs": {"market_taxes": {"enabled": True, "exempt": ["UP.US"]}}}
    )
    request = BacktestRequest(
        strategy=StrategyRef(class_path=MOMENTUM),
        universe=["UP.US"],
        cost_model="realistic",
        **WINDOW,
    )
    with french.context.lake() as lake:
        taxes = taxed_lab_costs(settings, request, lake).market_taxes
    assert taxes.facts["UP.US"].company_country == "FR"
    assert taxes.bps("UP.US", "buy", date(2026, 1, 5)) == 0.0


def test_a_us_backtest_pays_no_tax(services):
    costs = _backtest(services).costs
    assert costs is not None
    assert (costs.taxes, costs.tax_gaps) == ([], [])


def test_the_free_preset_charges_no_tax(french):
    costs = _backtest(french, cost_model="zero").costs
    assert costs is not None and costs.total == 0.0


def test_a_lab_run_keeps_the_facts_it_used(french):
    view = french.lab.run_lab(
        LabRunRequest(
            strategy=StrategyRef(class_path=MOMENTUM),
            universe=["UP.US", "DOWN.US"],
            budget=2,
            survival_tests=["oos"],
            hypothesis="Winners keep winning for months",
            premortem="Chop",
            **WINDOW,
        )
    )
    with french.context.state() as state:
        (run,) = state.sql("SELECT manifest_json FROM lab_runs WHERE id = ?", [view.run_id])
    costs = CostModelSettings.model_validate(json.loads(run["manifest_json"])["costs"])
    assert costs.market_taxes.facts["UP.US"].company_country == "FR"


def test_held_out_tickers_are_taxed_too(french):
    with french.context.lake() as lake:
        dataset = LabDataset(
            lake=lake, universe=["DOWN.US"], costs=CostModelSettings.realistic(), **WINDOW
        )
        taxed = _with_market_taxes(dataset, ["UP.US"])
    assert set(taxed.costs.market_taxes.facts) == {"UP.US"}
    assert dataset.costs.market_taxes.facts == {}


def test_the_cost_on_an_order_names_the_tax(french):
    # the shipped config names [backtest.costs], the bare test settings do not
    context = SimpleNamespace(
        settings=Settings(backtest={"costs": CostModelSettings.realistic()}),
        lake=french.context.lake,
    )
    estimator = order_costs(context, ["UP.US"], date(2026, 4, 1))  # type: ignore[arg-type]
    buy = estimator.estimate(side="buy", quantity=10.0, price=200.0, ticker="UP.US")
    sell = estimator.estimate(side="sell", quantity=10.0, price=200.0, ticker="UP.US")
    assert buy is not None and sell is not None
    assert buy.taxes == pytest.approx(10.0 * 200.0 * TAX, rel=1e-3)
    assert sell.taxes == 0.0
    assert buy.fees == pytest.approx(sell.fees, rel=1e-3)
    assert buy.total == pytest.approx(buy.spread_and_impact + buy.fees + buy.taxes)


def test_an_estimate_without_a_lake_leaves_the_tax_out():
    class NoLake:
        def lake(self):
            raise OSError("busy")

    costs = CostModelSettings.realistic()
    assert taxed_costs(NoLake(), costs, ["UP.US"], date(2026, 4, 1)) is costs  # type: ignore[arg-type]


def test_a_manual_paper_order_pays_the_tax(french):
    context = french.context
    with context.state() as state, context.lake() as lake:
        owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [DEFAULT_PORTFOLIO_ID])[
            0
        ]["owner_id"]
        book = ManualBook(
            portfolio_id=DEFAULT_PORTFOLIO_ID,
            owner_id=owner,
            risk=RiskPolicy(),
            initial_cash=10_000.0,
        )
        order = ManualOrder(
            portfolio_id=DEFAULT_PORTFOLIO_ID,
            ticker="UP.US",
            side="buy",
            quantity=2.0,
            reason="my own idea",
            actor=f"user:{owner}",
        )
        settings = context.settings.model_copy(
            update={
                "production": context.settings.production.model_copy(
                    update={"paper_fills": "close"}
                ),
                "backtest": context.settings.backtest.model_copy(
                    update={"costs": CostModelSettings.realistic()}
                ),
            }
        )
        result = place_manual_order(
            state,
            lake,
            order,
            book,
            build_tick_settings(settings, []),
            now=datetime(2026, 4, 1, 21, tzinfo=UTC),
        )
        (fill,) = state.sql(
            "SELECT price, fee FROM fills WHERE order_client_id = ?", [result.client_id]
        )
    assert fill["fee"] == pytest.approx(1.0 + 2.0 * fill["price"] * TAX, rel=1e-2)


def test_the_yearly_cost_of_a_live_amount_holds_the_tax():
    taxes = CostModelSettings.realistic().market_taxes.model_copy(
        update={"facts": {"MC.PA": TaxFacts(company_country="FR", kind="common_stock")}}
    )
    fills = [PaperFill("MC.PA", 10.0, 500.0), PaperFill("MC.PA", -10.0, 500.0)]

    def yearly(**extra) -> float:
        return amount_costs(
            fills, paper_value=1e5, amount=1e5, sessions=2, schedule="ibkr_fixed", **extra
        ).yearly_cost

    assert yearly(taxes=taxes) - yearly() == pytest.approx(10 * 500.0 * TAX / 2 * 252)


def test_a_trading_run_fills_paper_orders_with_the_tax(tmp_path, french):
    context = french.context
    settings = context.settings.model_copy(
        update={
            "production": context.settings.production.model_copy(update={"paper_fills": "close"}),
            "backtest": context.settings.backtest.model_copy(
                update={"costs": CostModelSettings.realistic()}
            ),
        }
    )
    from stonks.registry.store import StrategyRegistry
    from stonks.store.state import SqliteState

    state = SqliteState(tmp_path / "tick.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "tick-artifacts")
    sid = registry.register(
        BuyAndHold({"ticker": "UP.US", "allocation": 0.5}),
        reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
    )
    seed_status(registry, sid, "active")
    with context.lake() as lake:
        run_tick(
            state,
            lake,
            registry,
            build_tick_settings(settings, ["UP.US"]),
            as_of=date(2026, 3, 20),
        )
    (fill,) = state.sql("SELECT quantity, price, fee FROM fills")
    state.close()
    notional = fill["quantity"] * fill["price"]
    assert fill["fee"] > notional * TAX
    assert fill["fee"] < notional * TAX + 2.0
