"""The screener's metrics as factors (REQ-LEAD-RANK-2).

A person who screens on P/E or on the distance from a year high can rank,
test and trade on the same number. Each metric that states which end should
earn more and why (:attr:`~stonks.screener.metrics.base.ScreenMetric.hypothesis`)
is a factor under its own id. The value comes from the metric itself
(P44), so a screen, a tear sheet and a strategy read one number.

Point in time (P12): a value on a date reads bars to its close, the
statement version known on it from the day after its filing, dividends with
an ex date by then and the exchange rate known then
(:class:`~stonks.screener.data.ScreenData`). An intraday decision reads the
days closed before it. Money metrics are in US dollars, so names of
different currencies rank fairly. A name with no exchange rate has no value.

Each date is one set-based read for all names, so metrics of one group
share it (:class:`~stonks.factors.base.ScorecardFactor`).
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.cancel import checkpoint
from stonks.core.interval import Interval
from stonks.core.progress import step
from stonks.core.timeutil import day_end, day_start
from stonks.factors.base import Factor, FactorKind, ScorecardFactor, ScorecardTable
from stonks.factors.engine import PanelRequest, member_grid, read_bars
from stonks.screener.data import BAR_LOOKBACK_DAYS, BETA_BENCHMARK
from stonks.store.pit import PointInTimeLake

__all__ = ["ScreenMetricFactor", "factors"]

#: Money metrics are compared in this currency.
_CURRENCY = "USD"
_FUNDAMENTAL_TABLES = (
    "income_statement",
    "balance_sheet",
    "market_cap_history",
    "dividends",
    "fx_rates",
)


def _day(lake: Any, as_of: Any, interval: Interval | None) -> date:
    """The last day a decision on ``as_of`` knows whole."""
    if isinstance(lake, PointInTimeLake):
        return lake.known_through
    return PointInTimeLake(lake, as_of, decision_interval=interval).known_through


def _read(lake: Any, tickers: Sequence[str], day: date) -> Any:
    from stonks.screener.data import ScreenData

    whole = lake.pit_session.lake if isinstance(lake, PointInTimeLake) else lake
    return ScreenData(whole, tickers, day, base_currency=_CURRENCY)


class ScreenMetricFactor(ScorecardFactor):
    """One screen metric as a factor."""

    whole_window = False

    def __init__(self, metric: Any) -> None:
        self.id = self.metric = metric.id
        self.description = f"{metric.label}: {metric.description}"
        self.direction = metric.direction
        self.hypothesis = metric.hypothesis
        statements = metric.group == "fundamental"
        self.kind: FactorKind = "fundamental" if statements else "screen"
        self.family = "screen_company" if statements else "screen_price"
        self.group = metric.group
        self.tables = _FUNDAMENTAL_TABLES if statements else ("fx_rates",)
        self.bar_days = BAR_LOOKBACK_DAYS
        # metrics of one group share a table, so one of them reading the
        # benchmark (beta) makes it an input of all
        self.reference_tickers = () if statements else (BETA_BENCHMARK,)
        self.currency = _CURRENCY if metric.unit == "money" else None
        if statements:
            self.asset_classes = ("equity",)

    @property
    def scorecard(self) -> Hashable:
        return ("screen", self.group)

    def values_at(
        self,
        lake: Any,
        tickers: Sequence[str],
        as_of: datetime,
        interval: Interval = Interval.DAY_1,
    ) -> dict[str, float]:
        return _read(lake, tickers, _day(lake, as_of, interval)).metric(self.metric)

    def scorecard_table(
        self, lake: Any, request: PanelRequest, dates: pd.DatetimeIndex | None = None
    ) -> ScorecardTable:
        if dates is None:
            bars = read_bars(
                lake,
                request.universe,
                request.interval,
                day_start(request.start),
                day_end(request.end),
            )
            dates = pd.DatetimeIndex(sorted(pd.to_datetime(bars["timestamp"]).unique()))
        columns = request.universe
        place = {t: i for i, t in enumerate(columns)}
        wanted = [m.id for m in _metrics() if m.group == self.group]
        out = {m: np.full((len(dates), len(columns)), np.nan) for m in wanted}
        members = member_grid(request.membership, columns, dates)
        with step("scorecard", "Reading the metrics", total=len(dates), unit="date") as reading:
            for i, stamp in enumerate(dates):
                checkpoint()
                names = [t for t, member in zip(columns, members[i], strict=True) if member]
                if names:
                    data = _read(lake, names, _day(lake, stamp, request.interval))
                    for metric in wanted:
                        for ticker, value in data.metric(metric).items():
                            out[metric][i, place[ticker]] = value
                reading.advance()
        return ScorecardTable(dates, columns, out)


def _metrics() -> list[Any]:
    from stonks.screener.registry import all_metrics

    return [m for m in all_metrics() if m.hypothesis]


def factors() -> list[Factor]:
    return [ScreenMetricFactor(m) for m in _metrics()]
