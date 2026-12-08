"""Relative strength and leadership evidence of the ``investments_swing``
playbook engine (docs/strategies/investments-swing.md, design section
4.3). Evidence only: it ranks and reports, never gates.

:func:`strength` returns, per ticker, from its completed daily bars:

- ``rs20_index`` and ``rs20_sector``: the 20 session return minus the
  index's and the sector ETF's (R-4125-1, R-2457-1, R-4128-4's positive
  20 session ratio versus SPY).
- ``rs_high_market`` and ``rs_high_sector``: the RS line (close over the
  index, or over the ETF) made its 52 week high inside the last
  ``base_bars`` sessions (R-41-1: a priority indication, not a gate;
  R-40-1, R-2105-1). ``rs_high_both`` when it did against both (the larger
  ranking bonus of design C1).
- ``rs_trend``: the RS line higher than 30 and than 65 sessions ago (a 6
  to 13 week RS trend, R-68-1, R-950-1).
- The VF leadership tests over 63 sessions against the sector ETF (the
  index when there is no ETF), R-2255-1, R-2256-1, R-2257-1:
  ``up_capture`` above 1, ``down_capture`` under 1, and ``first_to_high``
  (the stock back within 2% of its 63 session high while the ETF is not).
  ``vf_tests`` counts the tests passed.
- ``mom4w``, ``mom12w``, ``mom24w``: 20, 60 and 120 session returns
  (R-1657-1, R-1659-1, R-1661-1).

A value whose window is not filled is left out (unavailable).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from stonks.features.swing_flow import capture_ratios
from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_data import align, bar_cache, daily_bars, warn_once
from stonks.strategies.examples._swing_types import SectorView

__all__ = ["strength", "strength_classic_values", "strength_of", "strength_params"]

_BARS = 260


def strength_params() -> list[Any]:
    return []


def strength_classic_values() -> dict[str, Any]:
    return {}


def _ret(c: np.ndarray, n: int) -> float | None:
    if len(c) <= n:
        return None
    a, b = float(c[-1 - n]), float(c[-1])
    if not (math.isfinite(a) and math.isfinite(b)) or a <= 0:
        return None
    return b / a - 1.0


def _rs_high(close: np.ndarray, bench: np.ndarray, window: int) -> bool | None:
    """The RS line's 52 week high falls inside the last ``window``
    sessions (ties count)."""
    with np.errstate(invalid="ignore", divide="ignore"):
        line = close / bench
    line = line[-252:]
    if len(line) < 252 or not np.isfinite(line).all():
        return None
    return bool(np.max(line[-window:]) >= np.max(line))


def strength_of(
    close: np.ndarray,
    index: np.ndarray | None,
    sector: np.ndarray | None,
    *,
    base_bars: int = 35,
) -> dict[str, Any]:
    """The evidence of one ticker from its closes and the index and ETF
    closes on the same sessions (NaN where they have no bar)."""
    c = np.asarray(close, dtype=float)
    out: dict[str, Any] = {}
    for key, n in (("mom4w", 20), ("mom12w", 60), ("mom24w", 120)):
        r = _ret(c, n)
        if r is not None:
            out[key] = r
    for name, bench in (("index", index), ("sector", sector)):
        if bench is None:
            continue
        b = np.asarray(bench, dtype=float)
        a, s = _ret(c, 20), _ret(b, 20)
        if a is not None and s is not None:
            out[f"rs20_{name}"] = a - s
        high = _rs_high(c, b, base_bars)
        if high is not None:
            out["rs_high_market" if name == "index" else "rs_high_sector"] = high
        if name == "index" and len(c) > 65:
            with np.errstate(invalid="ignore", divide="ignore"):
                line = c / b
            now, m30, m65 = line[-1], line[-31], line[-66]
            if all(math.isfinite(x) for x in (now, m30, m65)):
                out["rs_trend"] = bool(now > m30 and now > m65)
    if out.get("rs_high_market") is not None and out.get("rs_high_sector") is not None:
        out["rs_high_both"] = bool(out["rs_high_market"] and out["rs_high_sector"])
    peer = sector if sector is not None else index
    if peer is not None and len(c) > 63:
        b = np.asarray(peer, dtype=float)[-64:]
        cs = c[-64:]
        with np.errstate(invalid="ignore", divide="ignore"):
            rs, rb = np.diff(cs) / cs[:-1], np.diff(b) / b[:-1]
        up, down = capture_ratios(rs, rb)
        tests = 0
        if up is not None:
            out["up_capture"] = up
            tests += int(up > 1.0)
        if down is not None:
            out["down_capture"] = down
            tests += int(down < 1.0)
        if np.isfinite(cs).all() and np.isfinite(b).all():
            first = bool(cs[-1] >= 0.98 * cs.max() and b[-1] < 0.98 * b.max())
            out["first_to_high"] = first
            tests += int(first)
        out["vf_tests"] = tests
    return out


def strength(
    lake: Any,
    tickers: Sequence[str],
    as_of: Any,
    view: SectorView,
    params: Mapping[str, Any],
    bar_caches: LakeBarCaches | None = None,
) -> dict[str, Mapping[str, Any]]:
    """``{ticker: evidence}`` at a decision on ``as_of`` (module doc).
    Tickers without fresh bars get an empty mapping. Never raises."""
    out: dict[str, Mapping[str, Any]] = {}
    try:
        cache = bar_cache(lake, bar_caches)
        index = str(params.get("index_ticker", "SPY.US"))
        base_bars = int(params.get("base_bars", 35))
        index_bars = daily_bars(cache, index, as_of, _BARS + 40) if index else None
        etf_bars: dict[str, Any] = {}
        for t in dict.fromkeys(tickers):
            bars = daily_bars(cache, t, as_of, _BARS)
            if bars is None:
                out[t] = {}
                continue
            idx = align(index_bars, bars.stamps) if index_bars is not None else None
            etf = view.ticker_etf.get(t)
            sec = None
            if etf:
                if etf not in etf_bars:
                    etf_bars[etf] = daily_bars(cache, etf, as_of, _BARS + 40)
                if etf_bars[etf] is not None:
                    sec = align(etf_bars[etf], bars.stamps)
            out[t] = strength_of(bars.close, idx, sec, base_bars=base_bars)
    except Exception as exc:
        warn_once("strength_failed", error=str(exc))
    return out
