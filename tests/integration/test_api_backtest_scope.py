"""API backtests list only the request's names (P49, incident 2026-12-08).

A cross-sectional strategy with an empty ``universe`` param ranks every
name its point-in-time lake lists. The lab scopes that list to the run's
data tickers; the API backtest path did not, so one backtest loaded every
series in the lake into memory."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from stonks.app import lab as app_lab
from stonks.app.lab import BacktestRequest
from stonks.config import Settings
from stonks.core.interval import Interval
from stonks.strategies.examples.buy_and_hold import BuyAndHold


class _Lister(BuyAndHold):
    """Records the names its decision views list, and reads one reference."""

    seen: set[str]

    def data_tickers(self) -> tuple[str, ...]:
        return ("REF.US",)

    def estimate_return(self, ticker: str, as_of: date, lake: Any) -> float | None:
        self.seen.update(lake.bar_tickers(Interval.DAY_1))
        return super().estimate_return(ticker, as_of, lake)


def _add_extra_names(lake, names: list[str]) -> None:
    dates = pd.bdate_range(start="2025-10-01", end="2026-04-01")
    rows = [
        {
            "ticker": t,
            "timestamp": d,
            "open": 10.0,
            "high": 10.5,
            "low": 9.5,
            "close": 10.0,
            "adj_close": 10.0,
            "volume": 1000,
        }
        for t in names
        for d in dates
    ]
    lake.upsert_bars(pd.DataFrame(rows), Interval.DAY_1)


def test_api_backtest_lists_only_the_request_names(lake_trending):
    _add_extra_names(lake_trending, ["X1.US", "X2.US", "X3.US", "REF.US"])
    strategy = _Lister({"ticker": "UP.US"})
    strategy.seen = set()
    request = BacktestRequest(
        strategy={"strategy_id": "x"},
        universe=["UP.US", "FLAT.US"],
        start=date(2026, 1, 5),
        end=date(2026, 2, 27),
        benchmark="none",
    )
    app_lab.backtest_report(Settings(), strategy, request, lake_trending)
    assert strategy.seen == {"UP.US", "FLAT.US", "REF.US"}


def test_api_backtest_lists_the_benchmark_too(lake_trending, monkeypatch):
    seen = {}

    class Spy(app_lab.Backtester):
        def __init__(self, *, strategies, broker, lake, config):
            seen["config"] = config
            super().__init__(strategies=strategies, broker=broker, lake=lake, config=config)

    monkeypatch.setattr(app_lab, "Backtester", Spy)
    request = BacktestRequest(
        strategy={"strategy_id": "x"},
        universe=["UP.US"],
        start=date(2026, 1, 5),
        end=date(2026, 2, 27),
        benchmark="DOWN.US",
    )
    app_lab.backtest_report(Settings(), BuyAndHold({"ticker": "UP.US"}), request, lake_trending)
    assert seen["config"].listed_tickers == ("UP.US", "DOWN.US")
