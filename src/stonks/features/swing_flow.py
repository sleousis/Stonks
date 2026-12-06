"""Volume flow and cross-sectional breadth helpers for ``investments_swing``
(docs/strategies/investments-swing.md, design section 4.3).

Pure numpy and pandas. Every function reads only the arrays it is given,
oldest first, so the caller keeps them causal by passing history up to the
decision bar. Values are aligned to the input (NaN in warm-up).

- :func:`obv`: on-balance volume (R-1420-1, OBV rising in the base).
- :func:`cmf`: Chaikin money flow over ``n`` bars (21 by default).
- :func:`demand_days`: up closes in the top of their range on volume at
  least ``mult`` times the mean of the preceding ``window`` sessions
  (R-1421-1, R-1423-1). ``mult`` 1.5 and the top quarter are the defaults
  the design fixes; the 20 session window matches the breakout volume rule.
- :func:`repeated_demand`: two or more demand days within ``within`` bars.
- :func:`up_down_volume_ratio`: volume on up days over volume on down days
  across ``n`` bars (Komar, 1.1 or more is constructive, R-2779-2).
- :func:`power_spike`: volume at least ``mult`` times the 50 session mean
  (a flag only, never a signal; ``mult`` 3 is an assumption).
- :func:`excess_return`: a series' ``n`` bar return minus a benchmark's.
- :func:`capture_ratios`: up and down capture against a benchmark
  (VF leadership tests, R-2255-1).
- :func:`new_highs_lows` and :func:`breadth_above`: per bar counts of names
  at 52 week highs and lows and the share of names above an EMA, from a
  names x bars matrix (R-108-1, R-115-1).
- :func:`force_index` and :func:`historical_volatility`: Elder's Force
  Index (R-2990-2) and annualised close-to-close volatility (HV6 / HV100,
  a contraction flag only).
- :func:`flow_evidence`: the flow family of one candidate for the ranking
  (R-1420-1, R-1421-1, R-1423-1, R-2779-2, R-1086-1 CAN SLIM volume 1.4x).
  Evidence only: it ranks, never gates.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

__all__ = [
    "breadth_above",
    "capture_ratios",
    "cmf",
    "demand_days",
    "excess_return",
    "flow_evidence",
    "force_index",
    "historical_volatility",
    "new_highs_lows",
    "obv",
    "power_spike",
    "repeated_demand",
    "up_down_volume_ratio",
]


def _f(x: np.ndarray) -> np.ndarray:
    return np.asarray(x, dtype=float)


def obv(close: np.ndarray, volume: np.ndarray) -> np.ndarray:
    """On-balance volume, 0 on the first bar. A bar adds its volume on an
    up close, subtracts it on a down close and keeps the total when flat
    or when either close is missing."""
    c, v = _f(close), np.nan_to_num(_f(volume), nan=0.0)
    if len(c) == 0:
        return np.array([], dtype=float)
    with np.errstate(invalid="ignore"):
        step = np.sign(np.diff(c))
    step = np.nan_to_num(step, nan=0.0)
    return np.concatenate([[0.0], np.cumsum(step * v[1:])])


def _mean_before(values: np.ndarray, window: int) -> np.ndarray:
    """Mean of the ``window`` values before each bar (NaN in warm-up)."""
    s = pd.Series(_f(values))
    return np.asarray(s.shift(1).rolling(window, min_periods=window).mean(), dtype=float)


def _close_location(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    h, lo, c = _f(high), _f(low), _f(close)
    span = h - lo
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(span > 0, (c - lo) / np.where(span > 0, span, 1.0), 0.5)


def cmf(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, volume: np.ndarray, n: int = 21
) -> np.ndarray:
    """Chaikin money flow: the ``n`` bar sum of money flow volume over the
    ``n`` bar sum of volume. A zero-range bar has a multiplier of 0."""
    h, lo, c, v = _f(high), _f(low), _f(close), _f(volume)
    span = h - lo
    with np.errstate(invalid="ignore", divide="ignore"):
        mult = np.where(span > 0, ((c - lo) - (h - c)) / np.where(span > 0, span, 1.0), 0.0)
    mfv = pd.Series(mult * v).rolling(n, min_periods=n).sum()
    vol = pd.Series(v).rolling(n, min_periods=n).sum()
    with np.errstate(invalid="ignore", divide="ignore"):
        va = np.asarray(vol, dtype=float)
        return np.asarray(mfv, dtype=float) / np.where(va > 0, va, np.nan)


def demand_days(
    close: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    volume: np.ndarray,
    mult: float = 1.5,
    top_quarter: float = 0.75,
    window: int = 20,
) -> np.ndarray:
    """Bool per bar: an up close, close location at least ``top_quarter``
    and volume at least ``mult`` times the mean of the ``window`` sessions
    before the bar."""
    c, v = _f(close), _f(volume)
    prev = np.concatenate([[np.nan], c[:-1]]) if len(c) else c
    mean = _mean_before(v, window)
    loc = _close_location(high, low, close)
    with np.errstate(invalid="ignore"):
        out = (c > prev) & (loc >= top_quarter) & (mean > 0) & (v >= mult * mean)
    return np.asarray(out, dtype=bool)


def repeated_demand(flags: np.ndarray, within: int = 10) -> np.ndarray:
    """Bool per bar: at least two demand days in the last ``within`` bars
    (the bar itself included)."""
    f = np.asarray(flags, dtype=float)
    counts = np.asarray(pd.Series(f).rolling(within, min_periods=1).sum(), dtype=float)
    return counts >= 2


def up_down_volume_ratio(close: np.ndarray, volume: np.ndarray, n: int = 50) -> np.ndarray:
    """Per bar: total volume of up closes over total volume of down closes
    in the last ``n`` bars. NaN in warm-up or with no down volume."""
    c, v = _f(close), np.nan_to_num(_f(volume), nan=0.0)
    if len(c) == 0:
        return np.array([], dtype=float)
    with np.errstate(invalid="ignore"):
        d = np.concatenate([[np.nan], np.diff(c)])
    up = pd.Series(np.where(d > 0, v, 0.0)).rolling(n, min_periods=n).sum()
    down = pd.Series(np.where(d < 0, v, 0.0)).rolling(n, min_periods=n).sum()
    with np.errstate(invalid="ignore", divide="ignore"):
        da = np.asarray(down, dtype=float)
        return np.asarray(up, dtype=float) / np.where(da > 0, da, np.nan)


def power_spike(volume: np.ndarray, mean50: np.ndarray, mult: float = 3.0) -> np.ndarray:
    """Bool per bar: volume at least ``mult`` times ``mean50`` (a flag for
    the report, never a trading signal)."""
    v, m = _f(volume), _f(mean50)
    with np.errstate(invalid="ignore"):
        return np.asarray((m > 0) & (v >= mult * m), dtype=bool)


def excess_return(close: np.ndarray, bench: np.ndarray, n: int) -> float | None:
    """The last bar's ``n`` bar return of ``close`` minus ``bench``'s, both
    aligned to the same bars. ``None`` with too few bars or a missing or
    non-positive price at either end."""
    c, b = _f(close), _f(bench)
    if n < 1 or len(c) <= n or len(b) <= n:
        return None
    ends = (c[-1], c[-1 - n], b[-1], b[-1 - n])
    if any(not math.isfinite(x) or x <= 0 for x in ends):
        return None
    return float((c[-1] / c[-1 - n] - 1.0) - (b[-1] / b[-1 - n] - 1.0))


def capture_ratios(r: np.ndarray, r_bench: np.ndarray) -> tuple[float | None, float | None]:
    """``(up_capture, down_capture)``: the mean of ``r`` on the benchmark's
    up days over the benchmark's mean on those days, and the same on its
    down days. ``None`` for a side with no such days. NaN pairs are
    skipped."""
    a, b = _f(r), _f(r_bench)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    out: list[float | None] = []
    for mask in (b > 0, b < 0):
        if not mask.any():
            out.append(None)
            continue
        denom = float(b[mask].mean())
        out.append(float(a[mask].mean() / denom) if denom != 0 else None)
    return out[0], out[1]


def new_highs_lows(closes_matrix: np.ndarray, n: int = 252) -> tuple[np.ndarray, np.ndarray]:
    """Per bar (column), the number of names (rows) whose close is the
    highest, and the lowest, of their last ``n`` closes. A name counts only
    on bars where its full ``n`` bar window has no NaN."""
    m = np.atleast_2d(_f(closes_matrix))
    names, width = m.shape
    highs = np.zeros(width)
    lows = np.zeros(width)
    if width < n or names == 0:
        return highs, lows
    windows = np.lib.stride_tricks.sliding_window_view(m, n, axis=1)  # names x (w-n+1) x n
    full = np.asarray(~np.isnan(windows).any(axis=2), dtype=bool)
    last = m[:, n - 1 :]
    with np.errstate(invalid="ignore"):
        is_high = np.asarray(full, dtype=bool) & np.asarray(
            last >= np.nanmax(np.where(full[..., None], windows, -np.inf), axis=2), dtype=bool
        )
        is_low = np.asarray(full, dtype=bool) & np.asarray(
            last <= np.nanmin(np.where(full[..., None], windows, np.inf), axis=2), dtype=bool
        )
    highs[n - 1 :] = is_high.sum(axis=0)
    lows[n - 1 :] = is_low.sum(axis=0)
    return highs, lows


def breadth_above(closes_matrix: np.ndarray, ema: int = 50) -> np.ndarray:
    """Per bar, the share of names (rows) closing above their ``ema`` bar
    EMA (``adjust=False``), over the names with at least ``ema`` closes so
    far and a close that bar. NaN on a bar where no name counts."""
    m = np.atleast_2d(_f(closes_matrix))
    if m.size == 0:
        return np.array([], dtype=float)
    frame = pd.DataFrame(m.T)
    avg = frame.ewm(span=ema, adjust=False, ignore_na=True).mean().to_numpy().T
    seen = np.cumsum(~np.isnan(m), axis=1)
    valid = (seen >= ema) & ~np.isnan(m) & ~np.isnan(avg)
    with np.errstate(invalid="ignore"):
        above = (m > avg) & valid
    counted = valid.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(counted > 0, above.sum(axis=0) / np.maximum(counted, 1), np.nan)


def force_index(close: np.ndarray, volume: np.ndarray, span: int = 2) -> np.ndarray:
    """Elder's Force Index: the close change times volume, smoothed by an
    EMA of ``span`` bars (FI(2) for the triple screen's pullback, R-2990-2).
    NaN on the first bar."""
    c, v = _f(close), _f(volume)
    if len(c) == 0:
        return np.array([], dtype=float)
    raw = np.concatenate([[np.nan], np.diff(c) * v[1:]])
    return pd.Series(raw).ewm(span=span, adjust=False, ignore_na=True).mean().to_numpy(float)


def historical_volatility(close: np.ndarray, n: int) -> float | None:
    """Annualised standard deviation of the last ``n`` daily log returns,
    ``None`` with fewer than ``n + 1`` finite positive closes."""
    c = _f(close)[-(n + 1) :]
    if n < 2 or len(c) < n + 1 or not np.all(np.isfinite(c)) or np.any(c <= 0):
        return None
    return float(np.std(np.diff(np.log(c)), ddof=1) * math.sqrt(252.0))


def flow_evidence(bars: Any, ind: object | None = None, *, base_bars: int = 35) -> dict:
    """The flow evidence of one candidate on its last bar (design section
    4.3, rank family ``flow``). ``bars`` is a
    :class:`~stonks.strategies.examples._swing_types.Bars`; ``ind`` is
    accepted for the shared interface and not needed (every value comes
    from the bars, so the result is the same with or without a bank).

    Keys (a key is missing when its window is not filled):

    - ``demand_days``: constructive demand days in the last ``base_bars``
      (R-1421-1), ``repeated_demand`` two or more in the last 10 (R-1423-1);
    - ``obv_rising``: OBV higher than ``base_bars`` sessions ago (R-1420-1);
    - ``ud_ratio`` and ``ud_constructive`` (at least 1.1, R-2779-2);
    - ``cmf21`` and ``cmf_positive``;
    - ``canslim_volume``: last volume at least 1.4 times the 50 session mean
      before it (R-1086-1);
    - ``power_spike``: 3 times the 50 session mean, or 2 times on two of
      the last two sessions (a flag only);
    - ``hv6``, ``hv100`` and ``hv_contracted`` (HV6 under half of HV100);
    - ``force_index2``: the last FI(2).
    """
    close = _f(bars.close)
    high = _f(bars.high)
    low = _f(bars.low)
    volume = np.nan_to_num(_f(bars.volume), nan=0.0)
    n = len(close)
    out: dict[str, object] = {}
    if n < 2:
        return out
    flags = demand_days(close, high, low, volume)
    out["demand_days"] = int(flags[-base_bars:].sum())
    out["repeated_demand"] = bool(repeated_demand(flags, within=10)[-1])
    ob = obv(close, volume)
    if n > base_bars:
        out["obv_rising"] = bool(ob[-1] > ob[-1 - base_bars])
    ud = up_down_volume_ratio(close, volume, n=50)
    if math.isfinite(ud[-1]):
        out["ud_ratio"] = float(ud[-1])
        out["ud_constructive"] = bool(ud[-1] >= 1.1)
    cm = cmf(high, low, close, volume, n=21)
    if math.isfinite(cm[-1]):
        out["cmf21"] = float(cm[-1])
        out["cmf_positive"] = bool(cm[-1] > 0)
    mean50 = _mean_before(volume, 50)
    if math.isfinite(mean50[-1]) and mean50[-1] > 0:
        out["canslim_volume"] = bool(volume[-1] >= 1.4 * mean50[-1])
        spike3 = volume[-1] >= 3.0 * mean50[-1]
        spike2 = bool(np.all(volume[-2:] >= 2.0 * mean50[-1]))
        out["power_spike"] = bool(spike3 or spike2)
    hv6 = historical_volatility(close, 6)
    hv100 = historical_volatility(close, 100)
    if hv6 is not None:
        out["hv6"] = hv6
    if hv100 is not None:
        out["hv100"] = hv100
        if hv6 is not None:
            out["hv_contracted"] = bool(hv6 < 0.5 * hv100)
    fi = force_index(close, volume, 2)
    if math.isfinite(fi[-1]):
        out["force_index2"] = float(fi[-1])
    return out
