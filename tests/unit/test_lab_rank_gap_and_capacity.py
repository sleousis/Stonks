"""A lab run of a ranking strategy shows what its separate sell rank does,
counts both ways as trials (REQ-LEAD-RANK-12), and states the money at
which its costs double (REQ-LEAD-RANK-15)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.backtest.costs import AssetClassCosts, CostModelSettings, CurrencyConversionCosts
from stonks.core.interval import Interval
from stonks.lab.capacity import doubling_cash
from stonks.lab.dataset import LabDataset
from stonks.lab.objectives import build_objective
from stonks.lab.runner import LabRunner
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.survival.capacity import CapacityTest, RecordedCosts, trades_cost
from stonks.lab.survival.rank_gap import RankGapTest, gap_twin
from stonks.lab.trials import TrialLedger
from stonks.lab.tuning.grid import GridTuner
from stonks.store.state import SqliteState
from stonks.strategies.examples.factor_strategy import FactorStrategy
from tests.unit.test_learning_ranker import DATES, UNIVERSE, _closes, _lake

FACTOR = "Ref($close, 20)/$close"
FIXED = {"factor": FACTOR, "top_pct": 0.25, "sell_pct": 0.6}
COSTS = CostModelSettings(default=AssetClassCosts(half_spread_bps=5.0), impact_bps=100.0)


@pytest.fixture(scope="module")
def dataset() -> LabDataset:
    return LabDataset(
        lake=_lake(_closes()),
        universe=list(UNIVERSE),
        start=DATES[0].date(),
        end=DATES[-1].date(),
        interval=Interval.DAY_1,
        train_end=date(2024, 6, 28),
        costs=COSTS,
        benchmark="none",
    )


def test_only_a_strategy_with_a_lower_sell_rank_has_a_twin():
    twin = gap_twin(FactorStrategy(FIXED))
    assert twin is not None and twin.params["sell_pct"] == 0.0
    assert twin.params["factor"] == FACTOR and twin.params["top_pct"] == 0.25
    assert gap_twin(FactorStrategy(FIXED | {"sell_pct": 0.1})) is None
    assert gap_twin(object()) is None
    report = RankGapTest().run(FactorStrategy(FIXED | {"sell_pct": 0.0}), None)
    assert report.passed and report.notes.startswith("n/a")


def test_a_lab_run_shows_both_ways_and_counts_both(tmp_path, dataset):
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        ledger = TrialLedger(state, tmp_path / "artifacts")
        runner = LabRunner(
            tuner=GridTuner(grid_size=1),
            objective=build_objective("sharpe"),
            suite=SurvivalSuite([]),
            ledger=ledger,
            budget=1,
            preflight=False,
        )
        result = runner.run(FactorStrategy, dataset, fixed_params=FIXED)
        trials = ledger.trials(result.run_id)
    assert sorted(t.params["sell_pct"] for t in trials) == [0.0, 0.6]
    assert all(t.status == "ok" for t in trials)
    assert result.n_trials_run == result.n_trials_class == 2
    assert result.best_params["sell_pct"] == 0.6  # the winner is unchanged
    reports = {r.test_id: r for r in result.survival_reports}
    gap = reports["rank_gap"]
    assert gap.passed and gap.metrics["gap_turnover"] < gap.metrics["no_gap_turnover"]
    assert {"gap_cost", "no_gap_cost", "gap_cagr", "no_gap_cagr"} <= set(gap.metrics)
    assert "Without it" in gap.notes
    room = reports["capacity"]
    assert room.passed and room.metrics["tested_cash"] == 10_000.0
    assert room.metrics["doubling_cash"] > 10_000.0


def test_the_capacity_prices_the_same_trades_with_the_backtests_model(dataset):
    """Doubling the named amount's trades costs twice the tested share."""
    from dataclasses import replace

    from stonks.lab.backtesting import LAB_INITIAL_CASH, run_backtest_with_fills

    strategy = FactorStrategy(FIXED)
    report = CapacityTest().run(strategy, dataset)
    costs = RecordedCosts(COSTS)
    run, fills = run_backtest_with_fills(
        strategy, replace(dataset, costs=costs), dataset.val_window, benchmark=None
    )
    trades = costs.filled(fills)
    assert len(trades) == len(fills) > 0
    base = trades_cost(COSTS.build(), trades, 1.0)
    assert base == pytest.approx(run.trade_stats.costs_paid)
    assert report.metrics["tested_cost"] == pytest.approx(run.trade_stats.cost_drag_annual)
    times = report.metrics["doubling_cash"] / LAB_INITIAL_CASH
    assert trades_cost(COSTS.build(), trades, times) >= 2 * base
    assert trades_cost(COSTS.build(), trades, times / 1.25) < 2 * base


def test_the_capacity_counts_shares_in_another_currency(dataset):
    """A share in euros in a book in dollars: every trade counts, in dollars,
    with what changing the money cost (REQ-LAB-DATA-15)."""
    from dataclasses import replace

    from stonks.lab.backtesting import run_backtest_with_fills

    lake = _lake(_closes())
    euros = UNIVERSE[::2]
    lake.con.execute(
        "UPDATE instruments SET currency = CASE WHEN id = ANY(?) THEN 'EUR' ELSE 'USD' END", [euros]
    )
    lake.con.executemany(
        "INSERT INTO fx_rates (base_currency, quote_currency, observation_date, rate, source)"
        " VALUES ('EUR', 'USD', ?, ?, 'test')",
        [[d.date(), 1.25 + 0.0001 * i] for i, d in enumerate(DATES)],
    )
    charged = COSTS.model_copy(update={"conversion": CurrencyConversionCosts(spread_bps=10.0)})
    mixed = replace(dataset, lake=lake, costs=charged, account_currency="USD")
    costs = RecordedCosts(charged)
    run, fills = run_backtest_with_fills(
        FactorStrategy(FIXED), replace(mixed, costs=costs), mixed.val_window, benchmark=None
    )
    trades = costs.filled(fills)
    assert {f.ticker for f in fills} & set(euros)
    assert len(trades) == len(fills) > 0
    assert trades_cost(charged.build(), trades, 1.0) == pytest.approx(run.trade_stats.costs_paid)


def test_no_costs_have_nothing_to_double(dataset):
    from dataclasses import replace

    report = CapacityTest().run(FactorStrategy(FIXED), replace(dataset, costs=None))
    assert report.passed and report.notes.startswith("n/a")
    assert doubling_cash(lambda cash: 0.01, 1_000.0).doubling_cash is None


@pytest.mark.parametrize("model", ["sqrt_vol", "istar"])
def test_the_capacity_reads_the_volume_and_volatility_the_model_needs(dataset, model):
    """The recorded run pays what the plain backtest pays under an impact
    model that prices with average volume and volatility."""
    from dataclasses import replace

    from stonks.lab.backtesting import run_backtest

    priced = replace(dataset, costs=COSTS.model_copy(update={"impact_model": model}))
    strategy = FactorStrategy(FIXED)
    plain = run_backtest(strategy, priced, priced.val_window, benchmark=None)
    report = CapacityTest().run(strategy, priced)
    assert report.metrics["tested_cost"] == pytest.approx(plain.trade_stats.cost_drag_annual)
