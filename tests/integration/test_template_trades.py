"""Every starting template trades often enough on the stored test bars that a
first test is never "too few trades to judge" (REQ-FLOW-START-2).

The bars are deterministic random walks for sixteen stocks over three years,
with a short sell-off every two months or so,
with quarterly reports whose profit moves with the business, so the company
template has figures to read. The templates are never picked by a return
(P1): this checks only how often each trades.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.backtest.trades import with_trades
from stonks.core.types import Portfolio
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.store.lake import DuckDBLake
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules import TEMPLATES
from stonks.strategies.rules.sample import synthetic_bars
from tests.unit.test_quality_value import _quarter

#: Each template finishes at least this many trades (design section 15).
MIN_TRADES = 30
TICKERS = [f"T{i:02d}.US" for i in range(16)]
DAYS = 800
START, END = date(2022, 6, 1), date(2024, 12, 31)
SHARES = 100.0


@pytest.fixture(scope="module")
def stored_bars(tmp_path_factory) -> Iterator[DuckDBLake]:
    lake = build_stored_bars(tmp_path_factory.mktemp("bars") / "lake.duckdb")
    yield lake
    lake.close()


def _stock(n: int, rng: np.random.Generator) -> pd.DataFrame:
    """A random walk with a short sell-off every two months or so, as real
    stocks have, so a dip, a trend and a new high all happen."""
    moves = rng.normal(float(rng.uniform(0.0006, 0.0016)), 0.012, n)
    for start in range(30, n - 5, int(rng.integers(25, 45))):
        moves[start : start + 3] -= rng.uniform(0.018, 0.03)
    closes = 50.0 * float(rng.uniform(0.6, 1.6)) * np.exp(np.cumsum(moves))
    bars = synthetic_bars(n, seed=int(rng.integers(1_000_000)), start="2022-01-03")
    spread = closes * 0.01
    return bars.assign(
        open=closes, high=closes + spread, low=closes - spread, close=closes, adj_close=closes
    )


def build_stored_bars(path: Path) -> DuckDBLake:
    """The stored test bars: twelve stocks, three years, quarterly reports."""
    lake = DuckDBLake(path)
    lake.migrate()
    rng = np.random.default_rng(11)
    for i, ticker in enumerate(TICKERS):
        bars = _stock(DAYS, np.random.default_rng(100 + i))
        lake.upsert_prices(
            bars.assign(ticker=ticker, date=bars["timestamp"].dt.date).drop(columns="timestamp")
        )
        # Quarterly reports filed a month after each quarter: a profit near 5%
        # of the first price a year, and owners' money that gives near 20% on it.
        first = float(bars["close"].iloc[0])
        quarter = pd.date_range("2021-03-31", "2024-12-31", freq="QE")
        for end in quarter:
            profit = first * SHARES * 0.05 / 4 * float(rng.uniform(0.5, 1.5))
            _quarter(
                lake,
                ticker,
                end.date(),
                filing_date=end.date() + timedelta(days=30),
                net_income=profit,
                equity=first * SHARES * 0.25,
                shares=SHARES,
            )
    lake.upsert_instrument_profile(
        _rows_to_df([TickerProfile(id=t, asset_class="equity") for t in TICKERS])
    )
    return lake


def trades_of(lake: DuckDBLake, template_id: str) -> int:
    """Finished round trips, counted as a backtest result counts them."""
    broker = SimulatedBroker(portfolio=Portfolio(cash=100_000.0))
    report = Backtester(
        strategies=[RuleStrategy({"spec": TEMPLATES[template_id].spec})],
        broker=broker,
        lake=lake,
        config=BacktestConfig(start=START, end=END, universe=TICKERS),
    ).run()
    report = with_trades(report, broker.fills, reference_price=broker.reference_price)
    return sum(1 for trade in report.trades if not trade.is_open)


@pytest.mark.parametrize("template_id", list(TEMPLATES))
def test_each_template_finishes_enough_trades_on_the_stored_bars(stored_bars, template_id):
    trades = trades_of(stored_bars, template_id)
    assert trades >= MIN_TRADES, (template_id, trades)


def test_templates_are_titled_by_idea_and_say_when_they_fail_in_both_languages():
    names = [t.name.en for t in TEMPLATES.values()]
    assert names == [
        "Buy the dip in strong stocks",
        "Ride the trend",
        "Buy a new high",
        "Good companies at a fair price",
        "Move to the strongest each month",
        "Buy only in a rising market",
    ]
    for t in TEMPLATES.values():
        for said in (t.name, t.idea, t.fails, t.other_side):
            assert said.en.strip() and said.el.strip() and said.en != said.el, t.id
