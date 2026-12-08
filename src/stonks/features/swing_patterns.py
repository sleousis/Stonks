"""Price patterns behind the ``investments_swing`` playbook setups.

Pure numpy helpers (docs/strategies/investments-swing.md). Each reads only
the arrays it is given, and every value at bar ``i`` uses bars up to ``i``
only, so the caller keeps a decision causal by passing history up to it.
Rule ids (``R-<line>-<n>``) point at the playbook's rule list.

- ``swing_points`` and ``swing_pivots``: a swing high is a bar whose high
  is above the highs of the ``k`` bars on each side (R-532-1); its value
  is known only ``k`` bars later, so ``swing_pivots`` sets it on that
  confirmation bar.
- ``contractions``: the VCP's contractions between swing highs and the
  lows after them (R-109-1, R-2585-1).
- The candlestick lessons kept on 12 Nov (R-525-1) enter as the close
  location and the inside and outside bars below.
- ``close_location``: where the close sits in the day's range, 0 to 1
  (R-540-1, R-4004-3).
- ``narrow_range`` (NR7, R-1704-1, R-1824-1), ``nbar_envelope`` (the
  tightest 3 bar range, R-1714-1), ``inside_day`` and ``outside_day``
  (R-1701-1, R-1702-1).
- ``elder_impulse`` (R-806-1, R-2991-1: an unchanged slope is neutral),
  ``weekly_bars`` (completed weeks only, R-2996-1), ``force_index``.
- ``ichimoku`` (R-3194-1, an optional context lens, report only) and
  ``hv_ratio`` (R-987-1: HV6 over HV100 under 0.5 is supporting evidence
  of contraction, never a trigger).
- ``rsi_wilder`` (R-2220-1), ``macd_hist``, ``stochastic`` (R-74-1, the
  14, 3 setting is an assumption), ``efficiency_ratio`` (R-933-1),
  ``fib_levels`` (R-2205-1, R-2212-1, report and target option only).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

__all__ = [
    "Contraction",
    "close_location",
    "contractions",
    "efficiency_ratio",
    "elder_impulse",
    "ema",
    "fib_levels",
    "force_index",
    "hv_ratio",
    "ichimoku",
    "inside_day",
    "macd_hist",
    "narrow_range",
    "nbar_envelope",
    "outside_day",
    "rsi_wilder",
    "stochastic",
    "swing_pivots",
    "swing_points",
    "weekly_bars",
    "weekly_to_daily",
]


def _f(x: np.ndarray) -> np.ndarray:
    return np.asarray(x, dtype=float)


def _prev(x: np.ndarray) -> np.ndarray:
    x = _f(x)
    return np.concatenate([[np.nan], x[:-1]]) if len(x) else x


def ema(values: np.ndarray, span: int) -> np.ndarray:
    """Exponential mean, ``alpha = 2 / (span + 1)``, seeded on the first
    value (pandas ``ewm(span, adjust=False)``)."""
    return pd.Series(_f(values)).ewm(span=span, adjust=False).mean().to_numpy(dtype=float)


# ---- swings -----------------------------------------------------------------------


def swing_points(high: np.ndarray, low: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Positions of the swing highs and swing lows confirmed inside the
    arrays: a high above the highs of the ``k`` bars on each side (a low
    below the lows of the ``k`` bars on each side). Ties are not pivots."""
    h, lo = _f(high), _f(low)
    n = len(h)
    if k < 1 or n < 2 * k + 1:
        empty = np.array([], dtype=int)
        return empty, empty
    # Compare each centre with its neighbours slice by slice: the same test
    # as a (2k + 1) window, without building the windows (a hot path).
    hc, lc = h[k : n - k], lo[k : n - k]
    is_high = ~np.isnan(hc)
    is_low = ~np.isnan(lc)
    with np.errstate(invalid="ignore"):
        for j in range(1, k + 1):
            is_high &= (hc > h[k - j : n - k - j]) & (hc > h[k + j : n - k + j])
            is_low &= (lc < lo[k - j : n - k - j]) & (lc < lo[k + j : n - k + j])
    return np.flatnonzero(is_high) + k, np.flatnonzero(is_low) + k


def swing_pivots(high: np.ndarray, low: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Swing high and swing low values, NaN except on the bar each pivot
    is confirmed (``k`` bars after it), so bar ``i`` never sees a pivot
    that needs bars after ``i``."""
    n = len(high)
    sh = np.full(n, np.nan)
    sl = np.full(n, np.nan)
    hi_pos, lo_pos = swing_points(high, low, k)
    sh[hi_pos + k] = _f(high)[hi_pos]
    sl[lo_pos + k] = _f(low)[lo_pos]
    return sh, sl


@dataclass(frozen=True)
class Contraction:
    high: float
    low: float
    depth: float
    start: int  # position of the swing high


def contractions(high: np.ndarray, low: np.ndarray, k: int) -> list[Contraction]:
    """The contractions of a base (bars before the breakout): from the
    base's highest high, each swing high to the lowest low before the next
    swing high (or the end). Depth is ``(high - low) / high``."""
    h, lo = _f(high), _f(low)
    if len(h) == 0 or np.isnan(h).any() or np.isnan(lo).any():
        return []
    top = int(np.argmax(h))
    highs, _ = swing_points(h, lo, k)
    starts = [top] + [int(p) for p in highs if p > top]
    out: list[Contraction] = []
    for a, b in zip(starts, [*starts[1:], len(h)], strict=True):
        seg_low = float(lo[a:b].min())
        hi = float(h[a])
        if hi <= 0:
            return []
        out.append(Contraction(hi, seg_low, (hi - seg_low) / hi, a))
    return out


# ---- bars -------------------------------------------------------------------------


def close_location(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """``(close - low) / (high - low)``; 0.5 on a bar without a range."""
    h, lo, c = _f(high), _f(low), _f(close)
    span = h - lo
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(span > 0, (c - lo) / span, 0.5)
    out[np.isnan(span) | np.isnan(c)] = np.nan
    return out


def narrow_range(high: np.ndarray, low: np.ndarray, n: int = 7) -> np.ndarray:
    """True where the bar's range is the narrowest of the last ``n`` bars
    including it (NR7 for ``n = 7``)."""
    r = _f(high) - _f(low)
    out = np.zeros(len(r), dtype=bool)
    if n < 1 or len(r) < n:
        return out
    win = np.lib.stride_tricks.sliding_window_view(r, n)
    with np.errstate(invalid="ignore"):
        out[n - 1 :] = (win[:, -1] <= win.min(axis=1)) & ~np.isnan(win).any(axis=1)
    return out


def nbar_envelope(high: np.ndarray, low: np.ndarray, n: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """Highest high and lowest low of the ``n`` bars ending at each bar."""
    h = pd.Series(_f(high)).rolling(n, min_periods=n).max().to_numpy(dtype=float)
    lo = pd.Series(_f(low)).rolling(n, min_periods=n).min().to_numpy(dtype=float)
    return h, lo


def inside_day(high: np.ndarray, low: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return (_f(high) < _prev(high)) & (_f(low) > _prev(low))


def outside_day(high: np.ndarray, low: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return (_f(high) > _prev(high)) & (_f(low) < _prev(low))


# ---- oscillators ------------------------------------------------------------------


def macd_hist(close: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9) -> np.ndarray:
    line = ema(close, fast) - ema(close, slow)
    return line - ema(line, signal)


def elder_impulse(close: np.ndarray, ema_n: int = 13) -> np.ndarray:
    """1 green (EMA and MACD histogram both rising), -1 red (both
    falling), 0 otherwise; an unchanged slope is neutral (R-2991-1)."""
    e = ema(close, ema_n)
    h = macd_hist(close)
    de, dh = e - _prev(e), h - _prev(h)
    out = np.zeros(len(e))
    with np.errstate(invalid="ignore"):
        out[(de > 0) & (dh > 0)] = 1.0
        out[(de < 0) & (dh < 0)] = -1.0
    out[np.isnan(de) | np.isnan(dh)] = np.nan
    return out


def force_index(close: np.ndarray, volume: np.ndarray, span: int = 2) -> np.ndarray:
    raw = (_f(close) - _prev(close)) * _f(volume)
    return pd.Series(raw).ewm(span=span, adjust=False).mean().to_numpy(dtype=float)


def rsi_wilder(close: np.ndarray, n: int = 14) -> np.ndarray:
    """RSI with Wilder's smoothing (``alpha = 1 / n``), NaN for the first
    ``n`` bars."""
    c = _f(close)
    d = np.diff(c, prepend=np.nan)
    up = pd.Series(np.where(d > 0, d, 0.0))
    dn = pd.Series(np.where(d < 0, -d, 0.0))
    au = up.iloc[1:].ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    ad = dn.iloc[1:].ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    with np.errstate(invalid="ignore", divide="ignore"):
        rs = au.to_numpy() / ad.to_numpy()
        out = np.where(ad.to_numpy() == 0, 100.0, 100 - 100 / (1 + rs))
    out[np.isnan(au.to_numpy())] = np.nan
    return np.concatenate([[np.nan], out]) if len(c) else c


def _roll(x: np.ndarray, n: int, how: str) -> np.ndarray:
    """A full-window rolling ``how`` (max, min, mean, sum or std) of ``x``."""
    r = pd.Series(_f(x)).rolling(n, min_periods=n)
    return np.asarray(getattr(r, how)(), dtype=float)


def _positive(x: np.ndarray) -> np.ndarray:
    return np.where(x > 0, x, np.nan)


def stochastic(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, n: int = 14, smooth: int = 3
) -> tuple[np.ndarray, np.ndarray]:
    """Slow stochastic: %K is the ``smooth`` bar mean of the raw %K over
    ``n`` bars, %D the ``smooth`` bar mean of %K."""
    hh, ll = _roll(high, n, "max"), _roll(low, n, "min")
    with np.errstate(invalid="ignore", divide="ignore"):
        raw = (_f(close) - ll) / _positive(hh - ll) * 100.0
    k = _roll(raw, smooth, "mean")
    return k, _roll(k, smooth, "mean")


def efficiency_ratio(close: np.ndarray, n: int = 10) -> np.ndarray:
    """Kaufman's efficiency ratio: net move over the path, 0 to 1."""
    c = _f(close)
    net = np.full(len(c), np.nan)
    net[n:] = np.abs(c[n:] - c[:-n]) if n < len(c) else net[n:]
    step = np.abs(np.diff(c, prepend=np.nan))
    path = _roll(step, n, "sum")
    with np.errstate(invalid="ignore", divide="ignore"):
        return net / _positive(path)


def hv_ratio(close: np.ndarray, short: int = 6, long: int = 100) -> np.ndarray:
    """Historical volatility of ``short`` sessions over that of ``long``
    (log returns, sample deviation; the annualising factor cancels)."""
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.diff(np.log(_f(close)), prepend=np.nan)
        return _roll(r, short, "std") / _positive(_roll(r, long, "std"))


def ichimoku(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> dict[str, np.ndarray]:
    """Tenkan (9), kijun (26) and the cloud (spans of 26 and 52) as seen
    on each bar: the spans are displaced 26 bars forward, so bar ``i``
    reads spans computed on bar ``i - 26`` (causal). ``bull`` is the close
    over the cloud with tenkan over kijun."""
    c = _f(close)

    def mid(n: int) -> np.ndarray:
        return (_roll(high, n, "max") + _roll(low, n, "min")) / 2

    def shift(x: np.ndarray, k: int = 26) -> np.ndarray:
        out = np.full(len(x), np.nan)
        out[k:] = x[: len(x) - k] if k < len(x) else out[k:]
        return out

    tenkan, kijun = mid(9), mid(26)
    span_a = shift((tenkan + kijun) / 2)
    span_b = shift(mid(52))
    top = np.fmax(span_a, span_b)
    with np.errstate(invalid="ignore"):
        bull = (c > top) & (tenkan > kijun)
    return {
        "tenkan": tenkan,
        "kijun": kijun,
        "span_a": span_a,
        "span_b": span_b,
        "bull": bull,
    }


def fib_levels(a: float, b: float) -> dict[str, float]:
    """Retracements of the leg from ``a`` (start) to ``b`` (end) and the
    0.236 and 0.618 extensions beyond ``b``."""
    leg = b - a
    out = {f"r{int(r * 1000)}": b - r * leg for r in (0.236, 0.382, 0.5, 0.618, 0.786)}
    out["x236"] = b + 0.236 * leg
    out["x618"] = b + 0.618 * leg
    return out


# ---- weeks ------------------------------------------------------------------------


def weekly_bars(
    stamps: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Weekly bars (ISO weeks) and, for each daily bar, the index of the
    last COMPLETED week: the week before the bar's own week, since a week
    in progress is never complete on a daily bar (R-2996-1). -1 when no
    week is complete yet."""
    st = pd.DatetimeIndex(np.asarray(stamps))
    if len(st) == 0:
        return {k: np.array([]) for k in ("open", "high", "low", "close", "volume")}, np.array(
            [], dtype=int
        )
    week = (st - pd.to_timedelta(st.weekday, unit="D")).normalize().to_numpy()
    starts = np.flatnonzero(np.concatenate([[True], week[1:] != week[:-1]]))
    ends = np.concatenate([starts[1:], [len(st)]])
    o, h, lo, c, v = (_f(x) for x in (open_, high, low, close, volume))
    weekly = {
        "open": o[starts],
        "high": np.array([np.nanmax(h[a:b]) for a, b in zip(starts, ends, strict=True)]),
        "low": np.array([np.nanmin(lo[a:b]) for a, b in zip(starts, ends, strict=True)]),
        "close": c[ends - 1],
        "volume": np.array([np.nansum(v[a:b]) for a, b in zip(starts, ends, strict=True)]),
    }
    own = np.searchsorted(starts, np.arange(len(st)), side="right") - 1
    return weekly, own - 1


def weekly_to_daily(weekly_values: np.ndarray, completed: np.ndarray) -> np.ndarray:
    """A weekly series on the daily bars: each day gets the value of its
    last completed week (NaN before the first)."""
    vals = _f(weekly_values)
    out = np.full(len(completed), np.nan)
    ok = completed >= 0
    out[ok] = vals[completed[ok]]
    return out
