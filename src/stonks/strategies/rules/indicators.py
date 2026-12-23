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
from stonks.strategies.rules.spec import (
    AtrIndicator,
    CloseIndicator,
    DonchianHighIndicator,
    DonchianLowIndicator,
    EfficiencyRatioIndicator,
    EmaIndicator,
    FundamentalIndicator,
    KamaIndicator,
    RocIndicator,
    RsiIndicator,
    SmaIndicator,
    VolumeIndicator,
    ZScoreIndicator,
)

#: Warm-up multiple for recursive (exponentially smoothed) indicators.
RECURSIVE_WARMUP = 4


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


def compute_indicator(ind: object, bars: pd.DataFrame) -> pd.Series:
    """The indicator's series over ``bars`` (NaN while warming up)."""
    if bars.empty:
        return pd.Series(dtype=float)
    return _COMPUTE[type(ind)](ind, bars).astype(float)


def indicator_columns(ind: object) -> tuple[str, ...]:
    """The bar columns a price indicator reads."""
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
    """Bars needed for the indicator's value on the last bar to be warm."""
    if isinstance(ind, CloseIndicator | VolumeIndicator | FundamentalIndicator):
        return 1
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
