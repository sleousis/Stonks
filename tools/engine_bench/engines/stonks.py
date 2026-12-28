"""Stonks' own event engine, the one the lab and the tick use."""

from __future__ import annotations

from importlib.metadata import version as package_version
from pathlib import Path

import pandas as pd

from tools.engine_bench.cases import Case, CostRule
from tools.engine_bench.data import read_bars
from tools.engine_bench.engines.base import Engine
from tools.engine_bench.rule import RuleRun, Trade


def stamp_text(value: object) -> str:
    """A fill time as naive UTC ISO text, the form every engine reports."""
    stamp = pd.Timestamp(value)  # type: ignore[arg-type]
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert("UTC").tz_localize(None)
    return stamp.isoformat()


class StonksEngine(Engine):
    name = "stonks"
    order = 0

    def missing(self) -> str | None:
        return None

    def version(self) -> str:
        return package_version("stonks")

    def prepare(self, case: Case, bars: Path, work: Path) -> None:
        from stonks.core.interval import Interval
        from stonks.store.lake import DuckDBLake

        work.mkdir(parents=True, exist_ok=True)
        lake = DuckDBLake(work / "lake.duckdb")
        try:
            lake.migrate()
            frames = read_bars(bars)
            for ticker, frame in frames.items():
                rows = frame.assign(ticker=ticker, adj_close=frame["close"])
                lake.upsert_bars(rows, Interval.parse(case.interval))
            lake.con.executemany(
                "INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')",
                [[t] for t in frames],
            )
            lake.con.execute("CHECKPOINT")
        finally:
            lake.close()

    def run(self, case: Case, work: Path, cost: CostRule) -> list[RuleRun]:
        from stonks.backtest.engine import BacktestConfig, Backtester
        from stonks.backtest.simulated_broker import SimulatedBroker
        from stonks.core.interval import Interval
        from stonks.core.types import Portfolio
        from stonks.store.lake import DuckDBLake
        from tools.engine_bench.data import stamps, ticker_names
        from tools.engine_bench.engines._stonks_case import MovingAverageBook

        when = stamps(case)
        universe = ticker_names(case.tickers)
        interval = Interval.parse(case.interval)
        start, end = when[0].to_pydatetime(), when[-1].to_pydatetime()
        if case.interval == "1d":
            start, end = start.date(), end.date()  # type: ignore[assignment]
        out: list[RuleRun] = []
        lake = DuckDBLake(work / "lake.duckdb", read_only=True)
        try:
            for fast, slow in case.trial_params():
                strategy = MovingAverageBook(
                    {"fast": fast, "slow": slow, "slot": case.slot, "interval": case.interval}
                )
                broker = SimulatedBroker(
                    Portfolio(cash=case.capital), fee_per_trade=cost.fee_per_order
                )
                config = BacktestConfig(start=start, end=end, universe=universe, interval=interval)
                report = Backtester([strategy], broker, lake, config).run()
                trades = tuple(
                    sorted(
                        Trade(stamp_text(f.filled_at), f.ticker, f.side, f.quantity)
                        for f in broker.fills
                    )
                )
                out.append(RuleRun(trades, float(report.equity_curve[-1])))
        finally:
            lake.close()
        return out
