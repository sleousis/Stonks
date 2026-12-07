"""The first thrust (R-867-1), off by default.

After at least 20 closes under the 50 day SMA, the first close back over
it on volume (the thrust bar); the trigger is a close above the thrust
bar's high within two sessions. Stop: the thrust bar's low.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup, close_above, default_target
from stonks.strategies.examples._swing_setups._discipline import volume_confirmed
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["FirstThrust"]

_BELOW = 20


class FirstThrust(SwingSetup):
    id: ClassVar[str] = "first_thrust"
    family: ClassVar[Family] = "reversal"
    priority: ClassVar[int] = 112
    needs: ClassVar[frozenset[str]] = frozenset({"sma:50"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        n = len(bars)
        out: dict[int, Plan] = {}
        sma = ind.get("sma:50")
        confirmed = volume_confirmed(bars, ind, inputs, self.p)
        with np.errstate(invalid="ignore"):
            below = c < sma
        run = 0
        for s in range(1, n):
            run = run + 1 if below[s - 1] else 0
            if not (c[s] > sma[s] and run >= _BELOW and confirmed[s]):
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
