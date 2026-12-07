"""The third watch breakout (R-1884-1), off by default.

A 126 session high not exceeded in the prior 20 sessions and touched at
least twice within 3% (an assumption), then a close above it on 1.5 times
the 50 day mean volume. Stop: the 20 session low minus the buffer.
Target: the level plus the 126 session range height.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["ThirdWatch"]

_TOUCH = 0.03
_TOUCHES = 2
_QUIET = 20
_VOL = 1.5


class ThirdWatch(SwingSetup):
    id: ClassVar[str] = "third_watch"
    family: ClassVar[Family] = "breakout"
    priority: ClassVar[int] = 103
    needs: ClassVar[frozenset[str]] = frozenset(
        {"hh:126", "ll:126", "hh:20", "ll:20", "vmean:50", "atr:14"}
    )

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, v = bars.close, bars.high, bars.volume
        out: dict[int, Plan] = {}
        level, floor = ind.get("hh:126"), ind.get("ll:126")
        recent, low20 = ind.get("hh:20"), ind.get("ll:20")
        vmean, atr = ind.get("vmean:50"), ind.get("atr:14")
        with np.errstate(invalid="ignore"):
            hits = (c > level) & (recent < level) & (v >= _VOL * vmean)
        buffer = float(self.p["stop_buffer_atr"])
        for t in np.flatnonzero(hits).tolist():
            if t < max(inputs.first, 126):
                continue
            touches = h[t - 126 : t] >= level[t] * (1 - _TOUCH)
            # separate touches: count runs of touching bars
            runs = int(np.sum(touches[1:] & ~touches[:-1]) + touches[0])
            if runs < _TOUCHES:
                continue
            stop = float(low20[t]) - buffer * float(atr[t])
            plan = self.plan(
                bars,
                ind,
                t,
                t,
                stop,
                float(level[t] + (level[t] - floor[t])),
                pivot=float(level[t]),
                evidence={"touches": runs},
            )
            if plan is not None:
                out[t] = plan
        return out
