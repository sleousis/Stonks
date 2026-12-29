"""The Pine form of each measure (one entry per indicator model).

Each form gives the same number as :mod:`stonks.strategies.rules.indicators`
on the same candles. Where Pine's own function differs, the script brings its
own, and :data:`HELPERS` says why above it:

- A decision in Stonks reads the last ``window`` candles, so an exponential
  average starts again at the oldest of them. ``ta.ema`` starts at the first
  candle of the chart and ``ta.rma`` at a simple average.
- ``ta.atr`` smooths the true range the way Wilder did. Stonks takes its
  plain average.
- ``ta.stdev`` divides by the number of candles unless told otherwise, and
  treats tiny moves as none. Stonks divides by one less.

A measure with no form here cannot be exported: the export says so and gives
no script. ``tests/unit/pine/test_pine_formulas.py`` runs every form against
the indicator it stands for.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from stonks.strategies.rules.spec import (
    AtrIndicator,
    CloseIndicator,
    DonchianHighIndicator,
    DonchianLowIndicator,
    EfficiencyRatioIndicator,
    EmaIndicator,
    KamaIndicator,
    RocIndicator,
    RsiIndicator,
    SmaIndicator,
    VolumeIndicator,
    ZScoreIndicator,
)

_SMOOTH = """\
// An exponential average that starts at the oldest of the last `bars` candles,
// as every decision in Stonks does. ta.ema() starts at the first candle of the
// chart and ta.rma() at a simple average, so their early values differ.
// Gives the value now and the value one candle ago.
stonksSmooth(float src, float alpha, int bars) =>
    float run = na
    run := na(run[1]) ? src : alpha * src + (1 - alpha) * run[1]
    float start = nz(run[bars - 1] - src[bars - 1])
    float current = run - math.pow(1 - alpha, bars - 1) * start
    float before = run[1] - math.pow(1 - alpha, bars - 2) * start
    [current, before]"""

_RSI = """\
stonksRsiOf(float up, float down, bool anyUp, bool anyDown) =>
    anyDown and down > 0 ? 100 - 100 / (1 + up / down) : anyUp ? 100.0 : na

// RSI with Wilder's smoothing. 100 when no candle of the window fell, and
// unknown when none moved.
stonksRsi(int period, int bars) =>
    float move = close - close[1]
    float up = na(move) ? na : math.max(move, 0.0)
    float down = na(move) ? na : math.max(-move, 0.0)
    [upNow, upBefore] = stonksSmooth(up, 1.0 / period, bars - 1)
    [downNow, downBefore] = stonksSmooth(down, 1.0 / period, bars - 1)
    int sinceUp = nz(ta.barssince(up > 0), 1000000)
    int sinceDown = nz(ta.barssince(down > 0), 1000000)
    bool upInside = sinceUp < bars - 1
    bool downInside = sinceDown < bars - 1
    bool upInsideBefore = nz(sinceUp[1], 1000000) < bars - 2
    bool downInsideBefore = nz(sinceDown[1], 1000000) < bars - 2
    float current = stonksRsiOf(upNow, downNow, upInside, downInside)
    float before = stonksRsiOf(upBefore, downBefore, upInsideBefore, downInsideBefore)
    [current, before]"""

_SPREAD = """\
// The standard deviation of a sample: it divides by one less than the number
// of candles. Zero only when every value is the same.
stonksSpread(float src, int period) =>
    float mean = ta.sma(src, period)
    float top = ta.highest(src, period)
    float bottom = ta.lowest(src, period)
    float total = 0.0
    for i = 0 to period - 1
        total += math.pow(src[i] - mean, 2)
    top == bottom ? 0.0 : math.sqrt(total / (period - 1))"""

_ZSCORE = """\
// How many standard deviations the value is from its average. Unknown when
// every value of the window is the same.
stonksZscore(float src, int period) =>
    float mean = ta.sma(src, period)
    float spread = stonksSpread(src, period)
    spread > 0 ? (src - mean) / spread : na"""

_EFFICIENCY = """\
// Kaufman's efficiency ratio: the move over the period divided by the sum of
// the moves of each candle. Unknown when the price never moved.
stonksEfficiency(int period) =>
    float path = math.sum(math.abs(close - close[1]), period)
    float top = ta.highest(close, period + 1)
    float bottom = ta.lowest(close, period + 1)
    top > bottom ? math.abs(close - close[period]) / path : na"""

_KAMA = """\
// Kaufman's adaptive average, started from a close inside the last `bars`
// candles as Stonks does.
stonksKama(int period, int fast, int slow, int bars) =>
    float efficiency = nz(stonksEfficiency(period))
    float fastRate = 2.0 / (fast + 1)
    float slowRate = 2.0 / (slow + 1)
    float rate = math.pow(efficiency * (fastRate - slowRate) + slowRate, 2)
    int steps = math.min(bars, bar_index + 1) - period
    float before = na
    if steps >= 1
        float weight = 1.0
        float total = 0.0
        if steps >= 2
            for i = 1 to steps - 1
                total += weight * rate[i] * close[i]
                weight *= 1 - rate[i]
        before := total + weight * close[steps]
    float current = before + rate * (close - before)
    [current, before]"""

#: The script's own functions, in the order they must be defined, with the
#: ones each needs.
HELPERS: Mapping[str, tuple[str, tuple[str, ...]]] = {
    "smooth": (_SMOOTH, ()),
    "rsi": (_RSI, ("smooth",)),
    "spread": (_SPREAD, ()),
    "zscore": (_ZSCORE, ("spread",)),
    "efficiency": (_EFFICIENCY, ()),
    "kama": (_KAMA, ("efficiency",)),
}


@dataclass(frozen=True)
class PineMeasure:
    """How a script works out one measure."""

    #: The value now, or a call that gives the value now and one candle ago.
    code: str
    #: What it is, in plain words.
    label: str
    helper: str | None = None
    #: ``code`` gives a pair. The candle before is not simply yesterday's
    #: value for a measure that starts again with every window.
    pair: bool = False
    #: Drawn over the candles, because it is a price.
    on_price: bool = False
    volume: bool = False


def _plural(period: int) -> str:
    return "1 candle" if period == 1 else f"{period} candles"


def _close(ind: CloseIndicator) -> PineMeasure:
    return PineMeasure("close", "the close")


def _volume(ind: VolumeIndicator) -> PineMeasure:
    return PineMeasure("volume", "the volume", volume=True)


def _sma(ind: SmaIndicator) -> PineMeasure:
    return PineMeasure(
        f"ta.sma({ind.source}, {ind.period})",
        f"simple average of the {ind.source}, {_plural(ind.period)}",
        on_price=ind.source != "volume",
        volume=ind.source == "volume",
    )


def _ema(ind: EmaIndicator) -> PineMeasure:
    return PineMeasure(
        f"stonksSmooth({ind.source}, 2.0 / {ind.period + 1}, WINDOW)",
        f"exponential average of the {ind.source}, {_plural(ind.period)}",
        helper="smooth",
        pair=True,
        on_price=ind.source != "volume",
        volume=ind.source == "volume",
    )


def _rsi(ind: RsiIndicator) -> PineMeasure:
    return PineMeasure(
        f"stonksRsi({ind.period}, WINDOW)",
        f"RSI, {_plural(ind.period)}",
        helper="rsi",
        pair=True,
    )


def _roc(ind: RocIndicator) -> PineMeasure:
    return PineMeasure(
        f"close / close[{ind.period}] - 1",
        f"change of the close over {_plural(ind.period)} (0.05 is 5%)",
    )


def _zscore(ind: ZScoreIndicator) -> PineMeasure:
    return PineMeasure(
        f"stonksZscore({ind.source}, {ind.period})",
        f"distance of the {ind.source} from its average in standard deviations, "
        f"{_plural(ind.period)}",
        helper="zscore",
        volume=ind.source == "volume",
    )


def _atr(ind: AtrIndicator) -> PineMeasure:
    return PineMeasure(
        f"ta.sma(ta.tr(true), {ind.period})",
        f"plain average of the true range, {_plural(ind.period)} (ta.atr() smooths it instead)",
    )


def _donchian_high(ind: DonchianHighIndicator) -> PineMeasure:
    return PineMeasure(
        f"ta.highest(high, {ind.period})[1]",
        f"highest high of the {_plural(ind.period)} before this one",
        on_price=True,
    )


def _donchian_low(ind: DonchianLowIndicator) -> PineMeasure:
    return PineMeasure(
        f"ta.lowest(low, {ind.period})[1]",
        f"lowest low of the {_plural(ind.period)} before this one",
        on_price=True,
    )


def _efficiency(ind: EfficiencyRatioIndicator) -> PineMeasure:
    return PineMeasure(
        f"stonksEfficiency({ind.period})",
        f"efficiency ratio, {_plural(ind.period)}",
        helper="efficiency",
    )


def _kama(ind: KamaIndicator) -> PineMeasure:
    return PineMeasure(
        f"stonksKama({ind.period}, {ind.fast}, {ind.slow}, WINDOW)",
        f"Kaufman's adaptive average, {_plural(ind.period)}, from {ind.fast} to {ind.slow}",
        helper="kama",
        pair=True,
        on_price=True,
    )


FORMS: Mapping[type, Callable[..., PineMeasure]] = {
    CloseIndicator: _close,
    VolumeIndicator: _volume,
    SmaIndicator: _sma,
    EmaIndicator: _ema,
    RsiIndicator: _rsi,
    RocIndicator: _roc,
    ZScoreIndicator: _zscore,
    AtrIndicator: _atr,
    DonchianHighIndicator: _donchian_high,
    DonchianLowIndicator: _donchian_low,
    EfficiencyRatioIndicator: _efficiency,
    KamaIndicator: _kama,
}
