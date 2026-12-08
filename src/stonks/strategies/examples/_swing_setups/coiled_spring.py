"""The coiled spring (R-924-1, R-1840-1, R-1882-1), off by default.

After an advance (the close over a rising 50 day SMA), a narrowest-of-7
bar within 5% under the top of a constructive base; the trigger is a
close above that bar's high within two sessions, on volume. Stop: the
NR7 bar's low. Target: the base top plus the base height. HV6 over
HV100 (R-987-1) is recorded as supporting evidence, never a gate.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup, close_above, shifted
from stonks.strategies.examples._swing_setups._discipline import volume_confirmed
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["CoiledSpring"]

_NEAR_TOP = 0.05


class CoiledSpring(SwingSetup):
    id: ClassVar[str] = "coiled_spring"
    family: ClassVar[Family] = "breakout"
    priority: ClassVar[int] = 102

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        bb = int(params["base_bars"])
        return frozenset({"nr:7", "sma:50", "hv_ratio", f"hhi:{bb}", f"lli:{bb}"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        p = self.p
        bb = int(p["base_bars"])
        c, h, lo = bars.close, bars.high, bars.low
        out: dict[int, Plan] = {}
        top, bottom = ind.get(f"hhi:{bb}"), ind.get(f"lli:{bb}")
        sma50 = ind.get("sma:50")
        confirmed = volume_confirmed(bars, ind, inputs, p)
        with np.errstate(invalid="ignore"):
            setup = (
                (ind.get("nr:7") > 0)
                & (c >= top * (1 - _NEAR_TOP))
                & (c > sma50)
                & (sma50 > shifted(sma50, 10))
                & ((top - bottom) / top <= float(p["max_base_depth"]))
            )
        for s in np.flatnonzero(setup).tolist():
            t = close_above(c, float(h[s]), s, 2)
            if t is None or t < inputs.first or not confirmed[t]:
                continue
            height = float(top[s] - bottom[s])
            plan = self.plan(
                bars,
                ind,
                t,
                s,
                float(lo[s]),
                float(max(top[s], h[s])) + height,
                pivot=float(h[s]),
                evidence={"hv_ratio": float(ind.get("hv_ratio")[s])},
            )
            if plan is not None:
                out.setdefault(t, plan)
        return out
