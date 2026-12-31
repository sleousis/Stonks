"""Money added to a backtest on the way (REQ-LEAD-SIM-4)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.backtest.trades import with_trades
from stonks.core.types import Order, Portfolio
from stonks.store.lake import DuckDBLake
from stonks.strategies.base import BaseStrategy

DAYS = pd.bdate_range("2024-01-01", periods=60)


class AllIn(BaseStrategy):
    """Puts every whole share of free cash into one ticker each day."""

    id = "all_in"
    hypothesis = "None: a test."

    @classmethod
    def parameter_spec(cls):
        return []

    def estimate_return(self, ticker, as_of, lake):
        return 1.0

    def decide(self, my_picks, portfolio, prices, as_of):
        shares = portfolio.cash // prices["A.US"]
        if shares <= 0:
            return []
        return [Order(f"a:{as_of}", "A.US", "buy", shares, strategy_id=self.id)]


@pytest.fixture
def lake(tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        price = [10.0 if i < 30 else 20.0 for i in range(len(DAYS))]
        lake.upsert_prices(
            pd.DataFrame(
                {
                    "ticker": "A.US",
                    "date": [d.date() for d in DAYS],
                    "open": price,
                    "high": price,
                    "low": price,
                    "close": price,
                    "adj_close": price,
                    "volume": 1e6,
                }
            )
        )
        yield lake


def _run(lake, deposits=(), cash=1_000.0):
    broker = SimulatedBroker(Portfolio(cash=cash))
    config = BacktestConfig(
        start=DAYS[0].date(), end=DAYS[-1].date(), universe=["A.US"], deposits=tuple(deposits)
    )
    return with_trades(Backtester([AllIn({})], broker, lake, config).run(), broker.fills), broker


def test_a_deposit_is_invested_at_the_next_open_and_is_no_return(lake):
    saturday = date(2024, 1, 13)
    report, broker = _run(lake, [(saturday, 500.0), (DAYS[40].date(), 400.0)])
    assert [(at.date(), amount) for at, amount in report.deposits] == [
        (date(2024, 1, 15), 500.0),  # the first bar on or after its day
        (DAYS[40].date(), 400.0),
    ]
    assert [(f.filled_at.date(), f.quantity) for f in broker.fills] == [
        (DAYS[1].date(), 100.0),
        (date(2024, 1, 16), 50.0),
        (DAYS[41].date(), 20.0),
    ]
    assert report.value_curve is not None
    assert report.value_curve[-1] == pytest.approx(150 * 20.0 + 400.0)
    # the price doubled, and that is all the book made
    assert report.final_return == pytest.approx(1.0)
    assert report.equity_curve[-1] == pytest.approx(2_000.0)
    assert report.max_drawdown == pytest.approx(0.0)


def test_turnover_is_a_share_of_what_the_book_was_worth(lake):
    report, broker = _run(lake, [(DAYS[5].date(), 9_000.0)])
    traded = sum(f.quantity * f.price for f in broker.fills)
    assert report.value_curve is not None
    mean = sum(report.value_curve) / len(report.value_curve)
    years = (DAYS[-1] - DAYS[0]).days / 365.25
    assert report.trade_stats.turnover_annual == pytest.approx(traded / mean / years, rel=0.02)


def test_without_deposits_nothing_changes(lake):
    report, _ = _run(lake)
    late, _ = _run(lake, [(date(2025, 1, 1), 100.0)])  # after the last bar
    assert report.value_curve is None and report.deposits == ()
    assert late.value_curve is None and late.equity_curve == report.equity_curve


@pytest.mark.parametrize("amount", [0.0, -5.0, float("nan"), float("inf")])
def test_a_deposit_is_more_than_zero(amount):
    with pytest.raises(ValueError, match="deposit"):
        BacktestConfig(date(2024, 1, 1), date(2024, 2, 1), ["A.US"], deposits=((DAYS[0], amount),))
