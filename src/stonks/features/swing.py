"""Swing setup features: oscillators, trend gates, bases and ranges.

Pure pandas and numpy helpers behind the ``investments_swing`` strategy
(``docs/strategies/investments-swing.md``). Every function reads only the
bars it is given, so the caller keeps them causal by passing history up to
the decision bar.

- ``kdj``: the KDJ stochastic. RSV over ``n`` bars, K and D smoothed
  recursively with weight ``1/m`` from K = D = 50, J = 3K - 2D. A window
  with a zero high-low range keeps the previous K and D. NaN before ``n``
  bars. The 9, 3, 3 setting is the common implementation default, which
  the notes name.
- ``bollinger``: SMA plus or minus ``k`` population standard deviations
  (``ddof=0``), 20 and 2 by default.
- ``rs_line``: close over the index close on their common dates.
- ``ibd_weighted_return`` and ``percentile_ranks``: the IBD-style RS rank,
  ``0.4*r63 + 0.2*r126 + 0.2*r189 + 0.2*r252`` ranked 0 to 100 across a
  universe.
- ``trend_template``: Minervini's eight-condition Trend Template, 2017
  edition (Minervini, *Think and Trade Like a Champion*, 2017). The 52 week
  window is 252 bars and the 200 day SMA must rise over 21 bars.
- ``detect_base``: a base over the last ``base_bars`` bars with its pivot,
  depth, VCP contraction (three thirds with non-increasing range, last
  third at most 8% deep) and volume dry-up (10 bar mean volume at most the
  50 bar mean). The 8% and the dry-up rule come from Market Strength.
- ``detect_range``: a horizontal range over the last ``range_bars`` bars
  with touch counts per boundary. The touch count and tolerance are
  assumptions, the notes give no number.
- ``volume_multiple``: the last volume over the mean of the preceding
  ``window`` volumes.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

__all__ = [
    "Base",
    "Range",
    "TemplateResult",
    "bollinger",
    "detect_base",
    "detect_range",
    "ibd_weighted_return",
    "kdj",
    "kdj_arrays",
    "percentile_ranks",
    "rolling_extreme",
    "rs_line",
    "trend_template",
    "volume_multiple",
]

_IBD_WEIGHTS: tuple[tuple[int, float], ...] = ((63, 0.4), (126, 0.2), (189, 0.2), (252, 0.2))
_YEAR_BARS = 252


def kdj(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    n: int = 9,
    m1: int = 3,
    m2: int = 3,
) -> pd.DataFrame:
    """KDJ with columns ``k``, ``d`` and ``j`` on the index of ``close``.

    A bar whose window holds a NaN is NaN and leaves K and D unchanged.
    """
    k_out, d_out = kdj_arrays(
        np.asarray(high, dtype=float),
        np.asarray(low, dtype=float),
        np.asarray(close, dtype=float),
        n,
        m1,
        m2,
    )
    out = pd.DataFrame({"k": k_out, "d": d_out}, index=close.index)
    out["j"] = 3 * out["k"] - 2 * out["d"]
    return out


def rolling_extreme(values: np.ndarray, n: int, *, highest: bool) -> np.ndarray:
    """The max (``highest``) or min of each ``n``-bar window ending at each
    bar, NaN for the first ``n - 1`` bars and for a window holding a NaN:
    the values of pandas' ``rolling(n).max()`` (or ``min``), which are
    exact, without its per-call cost."""
    x = np.asarray(values, dtype=float)
    out = np.full(len(x), np.nan)
    if n < 1 or len(x) < n:
        return out
    windows = np.lib.stride_tricks.sliding_window_view(x, n)
    out[n - 1 :] = windows.max(axis=1) if highest else windows.min(axis=1)
    return out


def kdj_arrays(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int = 9, m1: int = 3, m2: int = 3
) -> tuple[np.ndarray, np.ndarray]:
    """K and D of :func:`kdj` as float arrays (J is ``3 * K - 2 * D``)."""
    if n < 1 or m1 < 1 or m2 < 1:
        raise ValueError("n, m1 and m2 must be >= 1")
    hh = rolling_extreme(high, n, highest=True).tolist()
    ll = rolling_extreme(low, n, highest=False).tolist()
    c = np.asarray(close, dtype=float).tolist()
    size = len(c)
    k_out = [math.nan] * size
    d_out = [math.nan] * size
    k_prev = d_prev = 50.0
    for i in range(size):
        if math.isnan(hh[i]) or math.isnan(ll[i]) or math.isnan(c[i]):
            continue
        span = hh[i] - ll[i]
        if span > 0:
            rsv = (c[i] - ll[i]) / span * 100.0
            k_prev = (1 - 1 / m1) * k_prev + rsv / m1
            d_prev = (1 - 1 / m2) * d_prev + k_prev / m2
        k_out[i] = k_prev
        d_out[i] = d_prev
    return np.array(k_out, dtype=float), np.array(d_out, dtype=float)


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    """Bollinger bands: columns ``middle``, ``upper``, ``lower``."""
    middle = close.rolling(n, min_periods=n).mean()
    std = close.rolling(n, min_periods=n).std(ddof=0)
    return pd.DataFrame(
        {"middle": middle, "upper": middle + k * std, "lower": middle - k * std},
        index=close.index,
    )


def rs_line(close: pd.Series, index_close: pd.Series) -> pd.Series:
    """Relative strength line, ``close / index_close`` on common dates only."""
    joined = pd.concat([close.rename("c"), index_close.rename("i")], axis=1, join="inner")
    joined = joined.dropna()
    joined = joined[joined["i"] > 0]
    return pd.Series(joined["c"] / joined["i"], dtype=float)


def ibd_weighted_return(close: np.ndarray) -> float | None:
    """IBD-style weighted return over the last 252 bars.

    ``None`` with fewer than 253 values or a missing or non-positive price at
    any of the five points it reads.
    """
    arr = np.asarray(close, dtype=float)
    if arr.ndim != 1 or len(arr) < _YEAR_BARS + 1:
        return None
    last = arr[-1]
    points = [last] + [arr[-1 - n] for n, _ in _IBD_WEIGHTS]
    if any(not math.isfinite(p) or p <= 0 for p in points):
        return None
    return float(sum(w * (last / arr[-1 - n] - 1.0) for n, w in _IBD_WEIGHTS))


def percentile_ranks(values: Mapping[str, float]) -> dict[str, float]:
    """Percentile rank 0 to 100 of each value. Ties share the average rank,
    a single value gets 100, NaN values are dropped."""
    clean = {
        key: float(v) for key, v in values.items() if v is not None and not math.isnan(float(v))
    }
    if not clean:
        return {}
    if len(clean) == 1:
        return dict.fromkeys(clean, 100.0)
    ranks = pd.Series(clean).rank(method="average")
    scale = 100.0 / (len(clean) - 1)
    return {str(key): float((r - 1.0) * scale) for key, r in ranks.items()}


@dataclass(frozen=True)
class TemplateResult:
    """Outcome of the Trend Template. ``checks`` maps each condition to
    True, False or None (data missing). ``passed`` needs all eight True."""

    passed: bool
    checks: dict[str, bool | None]


def _last(series: pd.Series) -> float | None:
    if series.empty:
        return None
    value = float(series.iloc[-1])
    return None if math.isnan(value) else value


def _sma(close: pd.Series, n: int) -> pd.Series:
    return pd.Series(close.rolling(n, min_periods=n).mean(), index=close.index, dtype=float)


def trend_template(
    close: pd.Series,
    high: pd.Series,
    low: pd.Series,
    rs_rank: float | None,
    *,
    min_above_low: float = 0.25,
    max_below_high: float = 0.25,
    min_rs_rank: float = 70.0,
    sma200_rising_bars: int = 21,
) -> TemplateResult:
    """Minervini's eight Trend Template conditions on the last bar."""
    c = _last(close)
    sma50 = _last(_sma(close, 50))
    sma150 = _last(_sma(close, 150))
    sma200_series = _sma(close, 200)
    sma200 = _last(sma200_series)
    sma200_before: float | None = None
    if len(sma200_series) > sma200_rising_bars:
        value = float(sma200_series.iloc[-1 - sma200_rising_bars])
        sma200_before = None if math.isnan(value) else value
    high52 = low52 = None
    if len(high) >= _YEAR_BARS and len(low) >= _YEAR_BARS:
        h_win = high.iloc[-_YEAR_BARS:]
        l_win = low.iloc[-_YEAR_BARS:]
        if not (h_win.isna().any() or l_win.isna().any()):
            high52 = float(h_win.max())
            low52 = float(l_win.min())

    def above(
        a: float | None, *bs: float | None, scale: float = 1.0, strict: bool = True
    ) -> bool | None:
        """``a`` above (or, not ``strict``, at least) ``b * scale`` for every
        ``b``; None when a value is missing."""
        if a is None or any(b is None for b in bs):
            return None
        floors = [float(b) * scale for b in bs if b is not None]
        return all(a > f if strict else a >= f for f in floors)

    checks: dict[str, bool | None] = {
        "price_above_sma150_sma200": above(c, sma150, sma200),
        "sma150_above_sma200": above(sma150, sma200),
        "sma200_rising": above(sma200, sma200_before),
        "sma50_above_sma150_sma200": above(sma50, sma150, sma200),
        "price_above_sma50": above(c, sma50),
        "above_52w_low": above(c, low52, scale=1 + min_above_low, strict=False),
        "near_52w_high": above(c, high52, scale=1 - max_below_high, strict=False),
        "rs_rank": None if rs_rank is None else bool(rs_rank >= min_rs_rank),
    }
    passed = all(v is True for v in checks.values())
    return TemplateResult(passed=passed, checks=checks)


@dataclass(frozen=True)
class Base:
    """A price base: pivot (highest high), low, depth from the pivot, the
    last contraction third's low and depth, and the VCP and dry-up flags."""

    pivot: float
    low: float
    depth: float
    last_contraction_low: float
    last_contraction_depth: float
    contracting: bool
    volume_dry: bool


def detect_base(
    high: pd.Series | np.ndarray,
    low: pd.Series | np.ndarray,
    close: pd.Series | np.ndarray,
    volume: pd.Series | np.ndarray,
    *,
    base_bars: int = 35,
    max_base_depth: float = 0.35,
    max_last_contraction: float = 0.08,
) -> Base | None:
    """The base over the last ``base_bars`` bars, or None when there are too
    few bars, a missing price, or a depth over ``max_base_depth``.

    Pass bars up to but excluding the signal bar.
    """
    if base_bars < 3 or len(high) < base_bars or len(low) < base_bars or len(close) < base_bars:
        return None
    h = np.asarray(high, dtype=float)[-base_bars:]
    lo = np.asarray(low, dtype=float)[-base_bars:]
    if np.isnan(h).any() or np.isnan(lo).any():
        return None
    pivot = float(h.max())
    base_low = float(lo.min())
    if pivot <= 0:
        return None
    depth = (pivot - base_low) / pivot
    if depth > max_base_depth:
        return None
    thirds = [
        (float(hp.max()), float(lp.min()))
        for hp, lp in zip(np.array_split(h, 3), np.array_split(lo, 3), strict=True)
    ]
    ranges = [hi - lo_ for hi, lo_ in thirds]
    last_hi, last_lo = thirds[-1]
    last_depth = (last_hi - last_lo) / last_hi if last_hi > 0 else math.inf
    non_increasing = all(b <= a for a, b in zip(ranges, ranges[1:], strict=False))
    contracting = non_increasing and last_depth <= max_last_contraction
    volume_dry = False
    if len(volume) >= 50:
        vol50 = np.asarray(volume, dtype=float)[-50:]
        if not np.isnan(vol50).any():
            volume_dry = bool(vol50[-10:].mean() <= vol50.mean())
    return Base(
        pivot=pivot,
        low=base_low,
        depth=float(depth),
        last_contraction_low=last_lo,
        last_contraction_depth=float(last_depth),
        contracting=bool(contracting),
        volume_dry=volume_dry,
    )


@dataclass(frozen=True)
class Range:
    """A horizontal range: boundaries, height over the lower boundary, and
    the number of bars touching each boundary."""

    upper: float
    lower: float
    height_pct: float
    upper_touches: int
    lower_touches: int


def detect_range(
    high: pd.Series | np.ndarray,
    low: pd.Series | np.ndarray,
    *,
    range_bars: int = 20,
    max_range_height: float = 0.15,
    min_touches: int = 2,
    touch_tolerance: float = 0.02,
) -> Range | None:
    """The range over the last ``range_bars`` bars, or None when there are
    too few bars, a missing price, a height over ``max_range_height`` or
    fewer than ``min_touches`` touches on either boundary.

    A bar touches the upper boundary when its high is within
    ``touch_tolerance`` of it, and the lower one likewise with its low.
    """
    if range_bars < 1 or len(high) < range_bars or len(low) < range_bars:
        return None
    h = np.asarray(high, dtype=float)[-range_bars:]
    lo = np.asarray(low, dtype=float)[-range_bars:]
    if np.isnan(h).any() or np.isnan(lo).any():
        return None
    upper = float(h.max())
    lower = float(lo.min())
    if lower <= 0:
        return None
    height = (upper - lower) / lower
    if height > max_range_height:
        return None
    upper_touches = int((h >= upper * (1 - touch_tolerance)).sum())
    lower_touches = int((lo <= lower * (1 + touch_tolerance)).sum())
    if upper_touches < min_touches or lower_touches < min_touches:
        return None
    return Range(
        upper=upper,
        lower=lower,
        height_pct=float(height),
        upper_touches=upper_touches,
        lower_touches=lower_touches,
    )


def volume_multiple(volume: pd.Series, window: int = 20) -> float | None:
    """Last volume over the mean of the ``window`` volumes before it. None
    with too few bars, a missing value or a non-positive mean."""
    if window < 1 or len(volume) < window + 1:
        return None
    vals = volume.iloc[-window - 1 :].to_numpy(dtype=float)
    if np.isnan(vals).any():
        return None
    mean = float(vals[:-1].mean())
    if mean <= 0:
        return None
    return float(vals[-1] / mean)
