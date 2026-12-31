"""The one place the lab turns a ``LabDataset`` + window into a backtest.

Objectives and survival tests all go through here so the dataset's
interval, universe and starting cash can't drift between call sites
(previously several of them silently backtested intraday datasets at 1d).

Every report carries its benchmark (BL-22): a ``BenchmarkedReport`` whose
``benchmark`` is computed by ``stonks.backtest.benchmark`` on the same bars
and timestamps, from ``getattr(dataset, "benchmark", "auto")`` unless the
caller passes ``benchmark=`` (``"none"`` turns it off).

A dataset with ``shorting`` set (roadmap 16.4) backtests a book that may
short: the config allows shorts and the broker gets the margin model and
the borrow fees.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from typing import Any

import pandas as pd

from stonks.backtest.benchmark import (
    DEFAULT_BENCHMARK,
    BenchmarkedReport,
    benchmark_curve,
    with_benchmark,
)
from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.fills import ExecutionSettings
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.backtest.trades import with_trades
from stonks.core.interval import Interval
from stonks.core.protocols import Strategy
from stonks.core.timeutil import day_end, day_start
from stonks.core.timing import measure, timed
from stonks.core.types import Fill, Portfolio
from stonks.fx.account import AccountMoney
from stonks.lab.dataset import data_tickers
from stonks.store.bars import bars_relation

#: Starting cash for every lab backtest, in the major unit of the account's
#: currency (10,000 pounds, not pence). Scores are scale-free
#: (Sharpe, returns), so the value only needs to be consistent.
LAB_INITIAL_CASH = 10_000.0

#: Default for ``benchmark=``: read the dataset's ``benchmark`` attribute.
FROM_DATASET = "__from_dataset__"


def backtest_config(
    dataset: Any, window: tuple[date | datetime, date | datetime]
) -> BacktestConfig:
    """Build a ``BacktestConfig`` for ``dataset`` over ``window``.

    The strategy lists only the run's data tickers (``listed_tickers``):
    the universe, the references (``for_strategy`` adds the strategy's
    ``data_tickers()``) and the benchmark. That is what a worker snapshot
    holds, so a serial run, a pooled run and every survival test rank the
    same names (RS-01), and no lab backtest reads every series in the lake
    (P49). A dataset with no members yet lists the whole lake."""
    start, end = window
    universe = list(dataset.universe)
    return BacktestConfig(
        start=start,
        end=end,
        universe=universe,
        interval=getattr(dataset, "interval", Interval.DAY_1),
        threshold=0.0,
        construction=getattr(dataset, "construction", None),
        universe_id=getattr(dataset, "universe_id", None),
        reused_members=getattr(dataset, "reused_members", None),
        allow_short=getattr(dataset, "shorting", None) is not None,
        lots=getattr(dataset, "lots", None),
        delisting=getattr(dataset, "delisting", None),
        account_currency=getattr(dataset, "account_currency", None),
        listed_tickers=tuple(data_tickers(dataset)) if universe else None,
    )


def lab_broker(dataset: Any) -> SimulatedBroker:
    """The simulated broker of every lab backtest on ``dataset``: its cost
    model and execution settings (fill model, settlement)."""
    costs = getattr(dataset, "costs", None)
    execution = getattr(dataset, "execution", None) or ExecutionSettings()
    broker = SimulatedBroker.from_execution(
        Portfolio(cash=LAB_INITIAL_CASH, positions={}),
        execution,
        cost_model=costs.build() if costs is not None else None,
    )
    shorting = getattr(dataset, "shorting", None)
    return broker if shorting is None else shorting.enable(broker)


def run_backtest(
    strategy: Strategy,
    dataset: Any,
    window: tuple[date | datetime, date | datetime],
    lake: Any = None,
    *,
    benchmark: str | None = FROM_DATASET,
) -> BenchmarkedReport:
    """Backtest ``strategy`` on ``dataset`` over ``window``, with the
    round-trip trade ledger (``report.trades``/``trade_stats``) and the
    benchmark (``report.benchmark``; ``None`` when off or unpriced) attached.

    ``lake`` overrides ``dataset.lake`` — survival tests that build a
    modified copy of the bars (permuted, perturbed) pass it here; the
    benchmark then comes from the same modified bars.
    """
    report, _ = run_backtest_with_fills(strategy, dataset, window, lake, benchmark=benchmark)
    return report


def run_backtest_with_fills(
    strategy: Strategy,
    dataset: Any,
    window: tuple[date | datetime, date | datetime],
    lake: Any = None,
    *,
    benchmark: str | None = FROM_DATASET,
) -> tuple[BenchmarkedReport, list[Fill]]:
    """:func:`run_backtest` plus every fill the simulated broker made, in
    fill order — for tests that look at trades rather than the equity
    curve (e.g. the trade-level runs test). The report's ``timing`` also
    counts what comes after the engine: the trade ledger and the benchmark."""
    with measure() as clock, timed("reporting"):  # the engine times its own parts
        report, fills = _priced_backtest(strategy, dataset, window, lake, benchmark)
    return replace(report, timing=clock.split()), fills


def _priced_backtest(
    strategy: Strategy,
    dataset: Any,
    window: tuple[date | datetime, date | datetime],
    lake: Any,
    benchmark: str | None,
) -> tuple[BenchmarkedReport, list[Fill]]:
    broker = lab_broker(dataset)
    lake = lake if lake is not None else dataset.lake
    config = backtest_config(dataset, window)
    backtester = Backtester(strategies=[strategy], broker=broker, lake=lake, config=config)
    report = backtester.run()
    fills = broker.fills
    report = with_trades(
        report,
        fills,
        trade_bars(lake, config, sorted({f.ticker for f in fills}), backtester.money),
        reference_price=broker.reference_price,
    )
    spec = (
        getattr(dataset, "benchmark", DEFAULT_BENCHMARK) if benchmark == FROM_DATASET else benchmark
    )
    curve = benchmark_curve(
        lake,
        spec,
        report.equity_dates,
        universe=config.universe,
        interval=config.interval,
        initial_value=report.equity_curve[0] if report.equity_curve else 1.0,
        currency=report.currency,
    )
    return with_benchmark(report, curve), list(fills)


@timed("reading")
def trade_bars(
    lake: Any, config: BacktestConfig, tickers: list[str], money: AccountMoney
) -> pd.DataFrame | None:
    """High/low/close of the traded tickers over the backtest window, for
    MAE/MFE and open-lot marks, in the money the fills are in; one query,
    skipped when nothing traded."""
    if not tickers:
        return None
    bars = lake.sql(
        f"""
        SELECT ticker, timestamp, high, low, close
          FROM {bars_relation(lake, tickers, config.interval)}
         WHERE ticker = ANY(?) AND interval = ? AND timestamp BETWEEN ? AND ?
         ORDER BY ticker, timestamp
        """,
        [tickers, config.interval.code, day_start(config.start), day_end(config.end)],
    )
    return money.bars_in_account(bars)
