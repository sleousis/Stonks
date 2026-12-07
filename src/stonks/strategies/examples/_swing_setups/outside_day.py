"""The outside day reversal in an uptrend's correction (R-982-1,
R-1702-1), off by default.

In an uptrend (EMA20 over EMA50) whose 10 session high came 3 to 7
sessions back (the correction), a bar with a low under the prior bar's
low and a close above the prior bar's high, closing in its top quarter
(close location at least 0.75). The trigger is a close above its high
within two sessions. Stop: its low.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import (
    SwingSetup,
    close_above,
    default_target,
    prev,
)
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["OutsideDay"]

_MIN_CLV = 0.75


class OutsideDay(SwingSetup):
    id: ClassVar[str] = "outside_day"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 105
    needs: ClassVar[frozenset[str]] = frozenset({"ema:20", "ema:50", "clv"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        n = len(bars)
        out: dict[int, Plan] = {}
        e20, e50, clv = ind.get("ema:20"), ind.get("ema:50"), ind.get("clv")
        with np.errstate(invalid="ignore"):
            setup = (lo < prev(lo)) & (c > prev(h)) & (clv >= _MIN_CLV) & (e20 > e50)
        for s in np.flatnonzero(setup).tolist():
            if s < 11 or s >= n - 1:
                continue
            back = 10 - int(np.argmax(h[s - 10 : s]))  # sessions since the 10 session high
            if not 3 <= back <= 7:
                continue
            t = close_above(c, float(h[s]), s, 2)
            if t is None or t < inputs.first:
                continue
            stop = float(lo[s])
            plan = self.plan(
                bars, ind, t, s, stop, default_target(float(h[s]), stop), ref=float(h[s])
            )
            if plan is not None:
                out.setdefault(t, plan)
        return out
