"""The Landry pullback (R-865-1, R-980-1, R-981-1), off by default.

A new two month (42 session) high, then 3 to 7 sessions of lower highs,
at most 15% deep from the high; the trigger is a close above the prior
bar's high. Stop: the pullback low.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup, default_target
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["LandryPullback"]

_HIGH_BARS = 42
_MIN_LOWER, _MAX_LOWER = 3, 7
_MAX_DEPTH = 0.15


class LandryPullback(SwingSetup):
    id: ClassVar[str] = "landry_pullback"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 107
    needs: ClassVar[frozenset[str]] = frozenset({f"hhi:{_HIGH_BARS}"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        n = len(bars)
        out: dict[int, Plan] = {}
        high42 = ind.get(f"hhi:{_HIGH_BARS}")
        with np.errstate(invalid="ignore"):
            new_high = h >= high42
        for m in np.flatnonzero(new_high).tolist():
            run = 0
            for s in range(m + 1, min(m + _MAX_LOWER, n - 2) + 1):
                if not h[s] < h[s - 1]:
                    break
                run += 1
                if run < _MIN_LOWER:
                    continue
                low = float(np.min(lo[m + 1 : s + 1]))
                if low < h[m] * (1 - _MAX_DEPTH):
                    break
                t = s + 1
                if t >= inputs.first and c[t] > h[s]:
                    plan = self.plan(
                        bars,
                        ind,
                        t,
                        m,
                        low,
                        max(float(h[m]), default_target(float(h[s]), low)),
                        ref=float(h[s]),
                        evidence={"lower_highs": run},
                    )
                    if plan is not None:
                        out.setdefault(t, plan)
                    break
        return out
