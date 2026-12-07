"""The inside day continuation (R-1701-1), off by default.

In an uptrend (close over EMA20 over EMA50), an inside bar; the trigger
is a close above the two-day high (the inside bar and its mother bar)
within two sessions. Stop: the mother bar's low.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.features.swing_patterns import inside_day
from stonks.strategies.examples._swing_setups._base import SwingSetup, close_above, default_target
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["InsideDay"]


class InsideDay(SwingSetup):
    id: ClassVar[str] = "inside_day"
    family: ClassVar[Family] = "trend"
    priority: ClassVar[int] = 104
    needs: ClassVar[frozenset[str]] = frozenset({"ema:20", "ema:50"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        out: dict[int, Plan] = {}
        e20, e50 = ind.get("ema:20"), ind.get("ema:50")
        with np.errstate(invalid="ignore"):
            setup = inside_day(h, lo) & (c > e20) & (e20 > e50)
        for s in np.flatnonzero(setup).tolist():
            level = float(max(h[s], h[s - 1]))
            t = close_above(c, level, s, 2)
            if t is None or t < inputs.first:
                continue
            stop = float(lo[s - 1])
            plan = self.plan(bars, ind, t, s, stop, default_target(level, stop), ref=level)
            if plan is not None:
                out.setdefault(t, plan)
        return out
