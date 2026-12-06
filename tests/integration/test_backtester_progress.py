"""A backtest reports live progress (docs/design/live-progress.md, 4.2):
"Loading data", then "Simulating" one day per bar, then "Computing
metrics". Progress never changes the result."""

from __future__ import annotations

import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.progress import ProgressTracker, tracking
from stonks.core.types import Portfolio
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.buy_and_hold import BuyAndHold


@pytest.fixture
def lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    dates = pd.bdate_range(start="2026-01-02", periods=21)
    closes = [100.0 + 5.0 * i for i in range(len(dates))]
    lake.upsert_prices(
        pd.DataFrame(
            {
                "ticker": "AAPL.US",
                "date": [d.date() for d in dates],
                "open": closes,
                "high": [c + 1 for c in closes],
                "low": [c - 1 for c in closes],
                "close": closes,
                "adj_close": closes,
                "volume": [1_000_000] * len(dates),
            }
        )
    )
    yield lake, dates
    lake.close()


def _run(lake, dates):
    broker = SimulatedBroker(portfolio=Portfolio(cash=10_000.0, positions={}))
    config = BacktestConfig(
        start=dates[0].date(), end=dates[-1].date(), universe=["AAPL.US"], threshold=0.0
    )
    strategy = BuyAndHold({"ticker": "AAPL.US", "allocation": 1.0})
    return Backtester(strategies=[strategy], broker=broker, lake=lake, config=config).run()


def test_backtest_steps_and_days(lake):
    lake_, dates = lake
    plain = _run(lake_, dates)
    tracker = ProgressTracker()
    tracker.start()
    with tracking(tracker):
        tracked = _run(lake_, dates)
    assert tracked.equity_curve == plain.equity_curve
    children = {c["key"]: c for c in tracker.snapshot()["root"]["children"]}
    assert list(children) == ["load", "simulate", "metrics"]
    simulate = children["simulate"]
    assert (simulate["label"], simulate["unit"], simulate["total"], simulate["done"]) == (
        "Simulating",
        "day",
        len(dates),
        len(dates),
    )
    assert all(c["status"] == "done" for c in children.values())
