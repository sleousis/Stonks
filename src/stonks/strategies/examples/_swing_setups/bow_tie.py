"""The bow tie (R-869-1), off by default.

The 10 day SMA, the 20 day EMA and the 30 day EMA fan out into up order
(SMA10 > EMA20 > EMA30) within 4 sessions of being out of order; then a
one bar correction (a lower close); the trigger is a close above that
bar's high on the next session or the one after. A close under the 20
day EMA cancels it. Stop: the lower of the correction low and EMA20.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import (
    SwingSetup,
    close_above,
    default_target,
    prev,
    shifted,
)
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["BowTie"]

_FAN_BARS = 4


class BowTie(SwingSetup):
    id: ClassVar[str] = "bow_tie"
    family: ClassVar[Family] = "trend"
    priority: ClassVar[int] = 109
    needs: ClassVar[frozenset[str]] = frozenset({"sma:10", "ema:20", "ema:30"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        out: dict[int, Plan] = {}
        s10, e20, e30 = ind.get("sma:10"), ind.get("ema:20"), ind.get("ema:30")
        with np.errstate(invalid="ignore"):
            ordered = (s10 > e20) & (e20 > e30)
            was = shifted(ordered.astype(float), _FAN_BARS) > 0
            fanned = ordered & ~was
            recent = (
                np.convolve(fanned.astype(int), np.ones(_FAN_BARS + 1, dtype=int))[: len(c)] > 0
            )
            setup = recent & ordered & (c < prev(c))
        for s in np.flatnonzero(setup).tolist():
            t = close_above(c, float(h[s]), s, 2, cancel=float(e20[s]))
            if t is None or t < inputs.first:
                continue
            stop = float(min(lo[s], e20[s]))
            plan = self.plan(
                bars, ind, t, s, stop, default_target(float(h[s]), stop), ref=float(h[s])
            )
            if plan is not None:
                out.setdefault(t, plan)
        return out
