"""The closed indicator registry behind rule specs.

Every indicator is a pure function of a bar window (oldest first, the
last row is the current bar) returning a float series aligned to it.
Callers only ever pass bars with ``timestamp <= as_of``, and no function
here shifts data backwards, so nothing can read the future. Lookbacks are
bar counts. Recursive indicators (EMA, RSI) are warmed up over a fixed
multiple of their period, so their value depends only on that window.

Company figures (:class:`FundamentalIndicator`) are not a function of the
bars: the interpreter asks its caller for them, one bar at a time.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, cast

import numpy as np
import pandas as pd

from stonks.features.indicators import efficiency_ratio, kama
from stonks.features.library import rolling_zscore, rsi, trailing_return
from stonks.strategies.rules.forecast import forecast_columns, forecast_values
from stonks.strategies.rules.formula import bars_needed, fields_of, formula_node, formula_values
from stonks.strategies.rules.longer import bars_per, closed_candles, period_ids
from stonks.strategies.rules.spec import (
    AtrIndicator,
    CloseIndicator,
    DonchianHighIndicator,
    DonchianLowIndicator,
    EfficiencyRatioIndicator,
    EmaIndicator,
    ForecastIndicator,
    FormulaIndicator,
    FundamentalIndicator,
    KamaIndicator,
    RocIndicator,
    RsiIndicator,
    ScoreIndicator,
    SmaIndicator,
    VolumeIndicator,
    ZScoreIndicator,
)

#: Warm-up multiple for recursive (exponentially smoothed) indicators.
RECURSIVE_WARMUP = 4

#: The most bars a decision reads, about 11 years of days.
MAX_WINDOW = 2800


def _col(bars: Any, name: str) -> Any:
    # a Series of one window, or (see compute_windows) a frame of many
    return bars[name].astype(float).reset_index(drop=True)


def _close(ind: CloseIndicator, bars: pd.DataFrame) -> pd.Series:
    return _col(bars, "close")


def _volume(ind: VolumeIndicator, bars: pd.DataFrame) -> pd.Series:
    return _col(bars, "volume")


def _sma(ind: SmaIndicator, bars: pd.DataFrame) -> pd.Series:
    # pandas leaves window aggregations unannotated; a Series' is a Series
    return cast(
        pd.Series, _col(bars, ind.source).rolling(ind.period, min_periods=ind.period).mean()
    )


def _ema(ind: EmaIndicator, bars: pd.DataFrame) -> pd.Series:
    src = _col(bars, ind.source)
    return cast(pd.Series, src.ewm(span=ind.period, adjust=False, min_periods=ind.period).mean())


def _rsi(ind: RsiIndicator, bars: pd.DataFrame) -> pd.Series:
    return rsi(_col(bars, "close"), ind.period)


def _roc(ind: RocIndicator, bars: pd.DataFrame) -> pd.Series:
    return trailing_return(_col(bars, "close"), ind.period)


def _zscore(ind: ZScoreIndicator, bars: pd.DataFrame) -> pd.Series:
    z = rolling_zscore(_col(bars, ind.source), ind.period)
    return cast(pd.Series, pd.to_numeric(z, errors="coerce")).astype(float)


def _zscore_windows(ind: ZScoreIndicator, bars: Any) -> Any:
    z = rolling_zscore(_col(bars, ind.source), ind.period)
    return z.apply(lambda c: pd.to_numeric(c, errors="coerce")).astype(float)


def _atr(ind: AtrIndicator, bars: pd.DataFrame) -> pd.Series:
    high, low, close = _col(bars, "high"), _col(bars, "low"), _col(bars, "close")
    prev = close.shift(1)
    true_range = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(
        axis=1
    )
    return cast(pd.Series, true_range.rolling(ind.period, min_periods=ind.period).mean())


def _atr_windows(ind: AtrIndicator, bars: Any) -> Any:
    high, low, close = _col(bars, "high"), _col(bars, "low"), _col(bars, "close")
    prev = close.shift(1)
    # the largest of the three ranges, skipping NaN like the frame max above
    widest = np.fmax(np.fmax(high - low, (high - prev).abs()), (low - prev).abs())
    return widest.rolling(ind.period, min_periods=ind.period).mean()


def _donchian_high(ind: DonchianHighIndicator, bars: pd.DataFrame) -> pd.Series:
    # shift(1): the channel is built from the bars before the current one,
    # so a close can break out of it.
    channel = cast(pd.Series, _col(bars, "high").rolling(ind.period, min_periods=ind.period).max())
    return cast(pd.Series, channel.shift(1))


def _donchian_low(ind: DonchianLowIndicator, bars: pd.DataFrame) -> pd.Series:
    channel = cast(pd.Series, _col(bars, "low").rolling(ind.period, min_periods=ind.period).min())
    return cast(pd.Series, channel.shift(1))


def _efficiency_ratio(ind: EfficiencyRatioIndicator, bars: pd.DataFrame) -> pd.Series:
    return efficiency_ratio(_col(bars, "close"), ind.period)


def _kama(ind: KamaIndicator, bars: pd.DataFrame) -> pd.Series:
    return kama(_col(bars, "close"), ind.period, ind.fast, ind.slow)


_COMPUTE: dict[type, Callable[..., pd.Series]] = {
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
    EfficiencyRatioIndicator: _efficiency_ratio,
    KamaIndicator: _kama,
}


#: Indicators whose code runs on a frame of many windows, one per column,
#: with pandas working each column alone, so every column is bit for bit the
#: one-window result. The rest (KAMA's own loop) go one window at a time.
_WINDOWED: dict[type, Callable[..., Any]] = {
    CloseIndicator: _close,
    VolumeIndicator: _volume,
    SmaIndicator: _sma,
    EmaIndicator: _ema,
    RsiIndicator: _rsi,
    RocIndicator: _roc,
    ZScoreIndicator: _zscore_windows,
    AtrIndicator: _atr_windows,
    DonchianHighIndicator: _donchian_high,
    DonchianLowIndicator: _donchian_low,
    EfficiencyRatioIndicator: _efficiency_ratio,
}


def needs_frame(ind: object) -> bool:
    """True for an indicator worked out from a window as a whole, two values
    at a time (:func:`last_pair`), instead of as a series over it."""
    return (
        isinstance(ind, FormulaIndicator | ForecastIndicator)
        or getattr(ind, "every", None) is not None
    )


def last_pair(ind: object, bars: pd.DataFrame) -> tuple[float, float]:
    """``(previous, current)`` on the last bar of a window (NaN: unknown)."""
    if not needs_frame(ind):
        series = compute_indicator(ind, bars)
        previous = float(series.iloc[-2]) if len(series) >= 2 else np.nan
        return previous, float(series.iloc[-1])
    columns = {c: bars[c].to_numpy(dtype=float) for c in indicator_columns(ind)}
    stamps = pd.to_datetime(bars["timestamp"]).to_numpy(dtype="datetime64[us]")
    current = whole_value(ind, stamps, columns)
    if len(bars) < 2:
        return np.nan, current
    return whole_value(ind, stamps[:-1], {c: v[:-1] for c, v in columns.items()}), current


def whole_value(ind: Any, stamps: np.ndarray, columns: Mapping[str, np.ndarray]) -> float:
    """The value of a :func:`needs_frame` indicator on the last bar."""
    if ind.every is None:
        return float(frame_values(ind, _rows(columns))[0])
    need = required_bars(ind)
    candles = closed_candles(period_ids(stamps, ind.every), columns, need)
    if candles is None:
        return np.nan
    if isinstance(ind, FormulaIndicator):
        held = {c: candles[c].to_numpy(dtype=float) for c in candles}
        return float(formula_values(ind.expression, _rows(held), last=1)[0, 0])
    return float(compute_indicator(ind, candles).iloc[-1])


def frame_values(ind: Any, columns: Mapping[str, np.ndarray]) -> np.ndarray:
    """A formula or a forecast on the last bar of every window. ``columns``
    holds ``(windows, bars)`` arrays."""
    if isinstance(ind, ForecastIndicator):
        return forecast_values(ind, columns)
    return formula_values(ind.expression, columns, last=1)[:, 0]


def _rows(columns: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {c: v[None, :] for c, v in columns.items()}


def window_bars(ind: Any) -> int:
    """Bars of the decision's own candles a decision reads for ``ind``."""
    need = required_bars(ind)
    every = getattr(ind, "every", None)
    return need if every is None else (need + 1) * bars_per(every)


def compute_indicator(ind: object, bars: pd.DataFrame) -> pd.Series:
    """The indicator's series over ``bars`` (NaN while warming up)."""
    if bars.empty:
        return pd.Series(dtype=float)
    return _COMPUTE[type(ind)](ind, bars).astype(float)


def indicator_columns(ind: object) -> tuple[str, ...]:
    """The bar columns a price indicator reads."""
    if isinstance(ind, ForecastIndicator):
        return forecast_columns(ind)
    if isinstance(ind, FormulaIndicator):
        return fields_of(formula_node(ind.expression))
    if isinstance(ind, VolumeIndicator):
        return ("volume",)
    if isinstance(ind, SmaIndicator | EmaIndicator | ZScoreIndicator):
        return (ind.source,)
    if isinstance(ind, AtrIndicator):
        return ("high", "low", "close")
    if isinstance(ind, DonchianHighIndicator):
        return ("high",)
    if isinstance(ind, DonchianLowIndicator):
        return ("low",)
    return ("close",)


def compute_windows(ind: object, columns: Mapping[str, np.ndarray]) -> np.ndarray:
    """:func:`compute_indicator` over many windows at once. Each array in
    ``columns`` is ``(n, k)``, one window of ``n`` bars per column; the
    result is ``(n, k)`` and its column ``j`` is bit for bit the series of
    window ``j``."""
    shape = next(iter(columns.values())).shape
    if shape[0] == 0 or shape[1] == 0:
        return np.full(shape, np.nan)
    windowed = _WINDOWED.get(type(ind))
    if windowed is not None:
        frames = {name: pd.DataFrame(values) for name, values in columns.items()}
        return windowed(ind, frames).to_numpy(dtype=float)
    out = np.empty(shape, dtype=float)
    for j in range(shape[1]):
        bars = pd.DataFrame({name: values[:, j] for name, values in columns.items()})
        out[:, j] = compute_indicator(ind, bars).to_numpy(dtype=float)
    return out


def required_bars(ind: object) -> int:
    """Bars (of the candles it reads) needed for the indicator's value on
    the last bar to be warm."""
    if isinstance(ind, CloseIndicator | VolumeIndicator | FundamentalIndicator | ScoreIndicator):
        return 1
    if isinstance(ind, FormulaIndicator):
        return bars_needed(ind.expression)
    if isinstance(ind, ForecastIndicator):
        return ind.context
    period = int(ind.period)
    if isinstance(ind, EmaIndicator):
        return RECURSIVE_WARMUP * period
    if isinstance(ind, KamaIndicator):
        return ind.period + RECURSIVE_WARMUP * ind.slow
    if isinstance(ind, RsiIndicator):
        return RECURSIVE_WARMUP * period + 1
    if isinstance(
        ind,
        RocIndicator
        | AtrIndicator
        | DonchianHighIndicator
        | DonchianLowIndicator
        | EfficiencyRatioIndicator,
    ):
        return period + 1
    return period
