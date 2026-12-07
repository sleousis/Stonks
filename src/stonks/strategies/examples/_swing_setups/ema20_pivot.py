"""The EMA20 pivot (R-2708-1, R-2708-2, R-2708-3), off by default.

Close over EMA20 over EMA50 over EMA200; within the last 20 sessions a
close reclaimed EMA20 from under it; since then every close held EMA20
(close basis) and the highest high since the reclaim is the pivot; the
trigger is a close above the pivot on twice the 21 session mean volume.
Stop: the lowest low since the pivot bar.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup, default_target
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["Ema20Pivot"]

_RECLAIM_BARS = 20
_VOL = 2.0


class Ema20Pivot(SwingSetup):
    id: ClassVar[str] = "ema20_pivot"
    family: ClassVar[Family] = "trend"
    priority: ClassVar[int] = 115
    needs: ClassVar[frozenset[str]] = frozenset({"ema:20", "ema:50", "ema:200", "vmean:21"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo, v = bars.close, bars.high, bars.low, bars.volume
        n = len(bars)
        out: dict[int, Plan] = {}
        e20, e50, e200, vmean = (ind.get(k) for k in ("ema:20", "ema:50", "ema:200", "vmean:21"))
        with np.errstate(invalid="ignore"):
            stack = (c > e20) & (e20 > e50) & (e50 > e200) & (v >= _VOL * vmean)
        for t in np.flatnonzero(stack).tolist():
            if t < max(inputs.first, _RECLAIM_BARS + 2) or t >= n:
                continue
            reclaim = None
            for r in range(t - 1, t - _RECLAIM_BARS - 1, -1):
                if c[r] > e20[r] and c[r - 1] < e20[r - 1]:
                    reclaim = r
                    break
            if reclaim is None or reclaim > t - 3:
                continue
            seg = slice(reclaim, t)
            if not (c[seg] >= e20[seg]).all():
                continue
            k = reclaim + int(np.argmax(h[seg]))
            pivot = float(h[k])
            if k >= t - 1 or not c[t] > pivot:
                continue
            stop = float(np.min(lo[k:t]))
            plan = self.plan(bars, ind, t, k, stop, default_target(pivot, stop), pivot=pivot)
            if plan is not None:
                out[t] = plan
        return out
