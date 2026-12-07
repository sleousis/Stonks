"""Elder's triple screen (R-805-1, R-2990-2), off by default;
Elder-filtered.

Screen one: the weekly Impulse of the last completed week is not red.
Screen two: a pullback, the 2 day Force Index under zero. Screen three:
a close above the prior bar's high. The daily Impulse must not be red
either, and the exit plan ``impulse`` leaves on a red daily Impulse.
Stop: the lower of the last two lows. Whether the close sits in the
value zone between the 13 and 26 day EMAs is evidence only (R-809-1).
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import (
    SwingSetup,
    default_target,
    elder_ok,
    prev,
)
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["TripleScreen"]


def _value_zone(ind: IndicatorBank, t: int, close: float) -> bool:
    a, b = float(ind.get("ema:13")[t]), float(ind.get("ema:26")[t])
    return min(a, b) <= close <= max(a, b)


class TripleScreen(SwingSetup):
    id: ClassVar[str] = "triple_screen"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 118
    needs: ClassVar[frozenset[str]] = frozenset(
        {"fi:2", "impulse", "weekly_impulse", "ema:13", "ema:26"}
    )

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        out: dict[int, Plan] = {}
        fi, weekly = ind.get("fi:2"), ind.get("weekly_impulse")
        with np.errstate(invalid="ignore"):
            hits = (prev(fi) < 0) & (c > prev(h)) & (weekly >= 0)
        for t in np.flatnonzero(hits).tolist():
            if t < inputs.first or not elder_ok(ind, t):
                continue
            stop = float(min(lo[t - 1], lo[t]))
            plan = self.plan(
                bars,
                ind,
                t,
                t - 1,
                stop,
                default_target(float(h[t - 1]), stop),
                ref=float(h[t - 1]),
                exit_plan="impulse",
                elder=True,
                evidence={"value_zone": _value_zone(ind, t, float(c[t]))},
            )
            if plan is not None:
                out[t] = plan
        return out
