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
    direction = -1
    hypothesis = (
        "Names that trade little pay their holders for being hard to sell. Fails once real "
        "trading costs are counted."
    )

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
    direction = -1
    hypothesis = (
        "Names that trade little pay their holders for being hard to sell. The median ignores "
        "a single large trade. Fails once real trading costs are counted."
    )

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
    direction = -1
    hypothesis = (
        "Last month's losers bounce as the selling pressure ends. Fails when the fall was "
        "real news."
    )
    sessions = MONTH


class Return3m(_TrailingReturn):
    id = "return_3m"
    label = "Return 3 months"
    group = "price"
    unit = "percent"
    description = "Total return over the last 63 sessions (adjusted closes)."
    hypothesis = (
        "Investors react slowly, so a quarter of strength tends to go on. Fails at sharp "
        "market turns."
    )
    sessions = QUARTER


class Return6m(_TrailingReturn):
    id = "return_6m"
    label = "Return 6 months"
    group = "price"
    unit = "percent"
    description = "Total return over the last 126 sessions (adjusted closes)."
    hypothesis = (
        "Half a year of strength tends to go on for some months. Fails when the market turns "
        "quickly."
    )
    sessions = HALF


class Return12m(_TrailingReturn):
    id = "return_12m"
    label = "Return 12 months"
    group = "price"
    unit = "percent"
    description = "Total return over the last 252 sessions (adjusted closes)."
    hypothesis = (
        "The past year's winners tend to keep winning for some months. Fails when a falling "
        "market rebounds."
    )
    sessions = YEAR


class Volatility3m(ScreenMetric):
    id = "volatility_3m"
    label = "Volatility 3 months"
    group = "price"
    unit = "percent"
    description = "Annualised standard deviation of daily log returns over 63 sessions."
    direction = -1
    hypothesis = (
        "Calm names have paid as much as wild ones for less risk, because many investors "
        "overpay for excitement. Fails in fast rising markets."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.volatility


class FromHigh52w(ScreenMetric):
    id = "from_high_52w"
    label = "From 52-week high"
    group = "price"
    unit = "percent"
    description = "Last adjusted close against the highest of the last 252 sessions (0 at a high)."
    hypothesis = (
        "Investors hesitate to pay a new high, so good news near one is priced in slowly. "
        "Fails after a long rise."
    )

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
    direction = -1
    hypothesis = "A name sold hard for two weeks tends to bounce. Fails in a steady fall."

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
    direction = -1
    hypothesis = (
        "A price far above its last month's average tends to come back. Fails in a strong trend."
    )
    sessions = 20


class FromSma50(_FromSma):
    id = "from_sma_50"
    label = "From 50-day average"
    group = "price"
    unit = "percent"
    description = "Last adjusted close against its 50-session simple average."
    hypothesis = (
        "A price above its 50-day average is in a trend that tends to go on. Fails in a "
        "market that moves sideways."
    )
    sessions = 50


class FromSma200(_FromSma):
    id = "from_sma_200"
    label = "From 200-day average"
    group = "price"
    unit = "percent"
    description = "Last adjusted close against its 200-session simple average."
    hypothesis = (
        "A price above its 200-day average is in a long trend that tends to go on. Fails at "
        "turning points."
    )
    sessions = 200


class RelativeVolume(ScreenMetric):
    id = "relative_volume"
    label = "Relative volume"
    group = "price"
    unit = "ratio"
    description = "The last session's volume over the average of the 20 sessions before it."
    hypothesis = (
        "Unusual trading brings new buyers to a name for some weeks. Fails when the volume "
        "comes from forced selling."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.relative_volume


class AtrPercent(ScreenMetric):
    id = "atr_pct"
    label = "ATR %"
    group = "price"
    unit = "percent"
    description = "Average true range of the last 14 sessions over the last close."
    direction = -1
    hypothesis = (
        "Names with small daily moves have paid as much as wild ones for less risk. Fails in "
        "fast rising markets."
    )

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
    direction = -1
    hypothesis = (
        "Investors who cannot borrow overpay for names that move more than the market, so low "
        "beta earns more for its risk. Fails in strong rising markets."
    )

    def compute(self, data: ScreenData) -> dict[str, float]:
        return data.beta
