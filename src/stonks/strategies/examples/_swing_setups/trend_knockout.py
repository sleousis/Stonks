"""The trend knockout (R-983-1, R-985-1), off by default.

In a strong trend (close over EMA50, EMA20 over EMA50 and EMA20 rising
over 10 sessions), a shakeout bar whose low takes out the lows of the two
bars before it; the trigger is a close back above the prior bar's high
within two sessions. Stop: the shakeout low.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import (
    SwingSetup,
    close_above,
    default_target,
    shifted,
)
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["TrendKnockout"]


class TrendKnockout(SwingSetup):
    id: ClassVar[str] = "trend_knockout"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 110
    needs: ClassVar[frozenset[str]] = frozenset({"ema:20", "ema:50"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        out: dict[int, Plan] = {}
        e20, e50 = ind.get("ema:20"), ind.get("ema:50")
        with np.errstate(invalid="ignore"):
            strong = (c > e50) & (e20 > e50) & (e20 > shifted(e20, 10))
            knock = (
                (lo < shifted(lo, 1))
                & (lo < shifted(lo, 2))
                & (shifted(strong.astype(float), 1) > 0)
            )
        for s in np.flatnonzero(knock).tolist():
            level = float(h[s - 1])
            t = close_above(c, level, s - 1, 3)
            if t is None or t <= s or t < inputs.first:
                continue
            stop = float(lo[s])
            plan = self.plan(bars, ind, t, s, stop, default_target(level, stop), ref=level)
            if plan is not None:
                out.setdefault(t, plan)
        return out
