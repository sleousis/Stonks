"""The 18 day average breakout (R-1510-1, R-1511-1, R-1523-1, R-1524-1),
off by default.

After a bar whose low touched the 18 day SMA, two sessions with lows over
it; the trigger is a close above their true high on the next session
only, otherwise the signal expires. Stop: the lower of the two lows.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup, default_target, shifted
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["Ma18Breakout"]


class Ma18Breakout(SwingSetup):
    id: ClassVar[str] = "ma18_breakout"
    family: ClassVar[Family] = "trend"
    priority: ClassVar[int] = 114
    needs: ClassVar[frozenset[str]] = frozenset({"sma:18"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        n = len(bars)
        out: dict[int, Plan] = {}
        sma = ind.get("sma:18")
        with np.errstate(invalid="ignore"):
            over = lo > sma
            setup = (
                over
                & (shifted(over.astype(float), 1) > 0)
                & (shifted((lo <= sma).astype(float), 2) > 0)
            )
        for s in np.flatnonzero(setup).tolist():
            t = s + 1
            if t >= n or t < inputs.first:
                continue
            level = float(max(h[s], h[s - 1], c[s - 2]))  # the true high of the two sessions
            if not c[t] > level:
                continue
            stop = float(min(lo[s], lo[s - 1]))
            plan = self.plan(bars, ind, t, s, stop, default_target(level, stop), ref=level)
            if plan is not None:
                out[t] = plan
        return out
