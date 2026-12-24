"""Price and liquidity metrics from daily bars up to the screen date. Each
reads a column of :attr:`ScreenData.price_stats`, so a screen over thousands
of tickers is one query, not a loop per ticker."""

from __future__ import annotations

from typing import ClassVar

from stonks.screener.data import HALF, MONTH, QUARTER, YEAR, ScreenData
from stonks.screener.metrics.base import ScreenMetric


class Price(ScreenMetric):
    id = "price"
    label = "Price"
    group = "price"
    unit = "money"
    description = "Last daily close on or before the date."

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.last_close


class DollarVolume20d(ScreenMetric):
    id = "dollar_volume_20d"
    label = "Dollar volume (20 days)"
    group = "price"
    unit = "money"
    description = "Average close times volume over the last 20 sessions."

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.dollar_volume


class TradedValueMedian20d(ScreenMetric):
    """The median day of the last 20 sessions, so one large block trade
    cannot make a thin name look liquid (REQ-LEAD-RANK-13)."""

    id = "traded_value_median_20d"
    label = "Median traded value (20 days)"
    group = "price"
    unit = "money"
    description = "Median close times volume over the last 20 sessions."

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.traded_value_median


class _TrailingReturn(ScreenMetric):
    sessions: ClassVar[int]

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.trailing_return(self.sessions)


class Return1m(_TrailingReturn):
    id = "return_1m"
    label = "Return 1 month"
    group = "price"
    unit = "percent"
    description = "Total return over the last 21 sessions (adjusted closes)."
    sessions = MONTH


class Return3m(_TrailingReturn):
    id = "return_3m"
    label = "Return 3 months"
    group = "price"
    unit = "percent"
    description = "Total return over the last 63 sessions (adjusted closes)."
    sessions = QUARTER


class Return6m(_TrailingReturn):
    id = "return_6m"
    label = "Return 6 months"
    group = "price"
    unit = "percent"
    description = "Total return over the last 126 sessions (adjusted closes)."
    sessions = HALF


class Return12m(_TrailingReturn):
    id = "return_12m"
    label = "Return 12 months"
    group = "price"
    unit = "percent"
    description = "Total return over the last 252 sessions (adjusted closes)."
    sessions = YEAR


class Volatility3m(ScreenMetric):
    id = "volatility_3m"
    label = "Volatility 3 months"
    group = "price"
    unit = "percent"
    description = "Annualised standard deviation of daily log returns over 63 sessions."

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.volatility


class FromHigh52w(ScreenMetric):
    id = "from_high_52w"
    label = "From 52-week high"
    group = "price"
    unit = "percent"
    description = "Last adjusted close against the highest of the last 252 sessions (0 at a high)."

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.from_high


# ---- technical metrics (REQ-UNIV-SCR-7) -------------------------------------------------


class Rsi14(ScreenMetric):
    id = "rsi_14"
    label = "RSI (14)"
    group = "price"
    unit = "ratio"
    description = (
        "Relative strength index over 14 sessions with Wilder's smoothing, 0 to 100."
        " Above 70 reads as overbought, below 30 as oversold."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.rsi


class _FromSma(ScreenMetric):
    sessions: ClassVar[int]

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.distance_from_sma(self.sessions)


class FromSma20(_FromSma):
    id = "from_sma_20"
    label = "From 20-day average"
    group = "price"
    unit = "percent"
    description = "Last adjusted close against its 20-session simple average."
    sessions = 20


class FromSma50(_FromSma):
    id = "from_sma_50"
    label = "From 50-day average"
    group = "price"
    unit = "percent"
    description = "Last adjusted close against its 50-session simple average."
    sessions = 50


class FromSma200(_FromSma):
    id = "from_sma_200"
    label = "From 200-day average"
    group = "price"
    unit = "percent"
    description = "Last adjusted close against its 200-session simple average."
    sessions = 200


class RelativeVolume(ScreenMetric):
    id = "relative_volume"
    label = "Relative volume"
    group = "price"
    unit = "ratio"
    description = "The last session's volume over the average of the 20 sessions before it."

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.relative_volume


class AtrPercent(ScreenMetric):
    id = "atr_pct"
    label = "ATR %"
    group = "price"
    unit = "percent"
    description = "Average true range of the last 14 sessions over the last close."

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.atr_pct


class Beta(ScreenMetric):
    id = "beta"
    label = "Beta"
    group = "price"
    unit = "ratio"
    description = (
        "How much the price moves with the benchmark (SPY.US unless the screen names"
        " another), from up to a year of daily returns."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.beta
