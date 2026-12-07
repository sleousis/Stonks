"""Support reversals (R-922-1, R-3787-1, R-3884-1), off by default.

``support_bounce_mode``:

- ``bounce``: the low comes within 2% of the 60 session low (support) and
  the bar closes in its upper half; the trigger is a close above its high
  within two sessions. Stop under the support.
- ``range_reversion``: inside a tight range (the range breakout's range
  rules), a close back above the lower boundary after a low at it;
  target the upper boundary.
- ``spring``: the low pierces under the range's lower boundary and the
  close comes back inside (a Wyckoff spring); the trigger is a close
  above the spring bar's high. Stop under the spring low.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.features.swing import detect_range
from stonks.strategies.examples._swing_setups._base import (
    SwingSetup,
    close_above,
    default_target,
    spec,
)
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["SupportBounce"]

_SUPPORT_BARS = 60
_NEAR = 0.02


class SupportBounce(SwingSetup):
    id: ClassVar[str] = "support_bounce"
    family: ClassVar[Family] = "reversal"
    priority: ClassVar[int] = 116

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [
            spec(
                "support_bounce_mode",
                "categorical",
                "bounce",
                ["bounce", "range_reversion", "spring"],
                "Bounce off support, revert inside a range, or a spring under it.",
            )
        ]

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        rb = int(params["range_bars"])
        return frozenset({f"ll:{_SUPPORT_BARS}", "clv", "atr:14", f"hh:{rb}", f"ll:{rb}"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        mode = str(self.p["support_bounce_mode"])
        c, h, lo = bars.close, bars.high, bars.low
        out: dict[int, Plan] = {}
        buffer = float(self.p["stop_buffer_atr"]) * ind.get("atr:14")
        if mode == "bounce":
            support = ind.get(f"ll:{_SUPPORT_BARS}")
            with np.errstate(invalid="ignore"):
                setup = (lo <= support * (1 + _NEAR)) & (ind.get("clv") >= 0.5)
            for s in np.flatnonzero(setup).tolist():
                t = close_above(c, float(h[s]), s, 2)
                if t is None or t < inputs.first:
                    continue
                stop = float(min(lo[s], support[s]) - buffer[s])
                plan = self.plan(
                    bars, ind, t, s, stop, default_target(float(h[s]), stop), ref=float(h[s])
                )
                if plan is not None:
                    out.setdefault(t, plan)
            return out
        rb = int(self.p["range_bars"])
        upper, lower = ind.get(f"hh:{rb}"), ind.get(f"ll:{rb}")
        with np.errstate(invalid="ignore", divide="ignore"):
            tight = (upper - lower) / lower <= float(self.p["max_range_height"])
            if mode == "spring":
                setup = tight & (lo < lower) & (c > lower)
            else:
                setup = tight & (lo <= lower * (1 + float(self.p["touch_tolerance"]))) & (c > lower)
        for s in np.flatnonzero(setup).tolist():
            if s < rb:
                continue
            rng = detect_range(
                h[s - rb : s],
                lo[s - rb : s],
                range_bars=rb,
                max_range_height=float(self.p["max_range_height"]),
                min_touches=int(self.p["min_touches"]),
                touch_tolerance=float(self.p["touch_tolerance"]),
            )
            if rng is None:
                continue
            t = close_above(c, float(h[s]), s, 2) if mode == "spring" else s
            if t is None or t < inputs.first:
                continue
            stop = float(lo[s] - buffer[s]) if mode == "spring" else float(rng.lower - buffer[s])
            plan = self.plan(
                bars,
                ind,
                t,
                s,
                stop,
                rng.upper,
                ref=float(h[s]),
                evidence={"mode": mode, "range": (rng.lower, rng.upper)},
            )
            if plan is not None:
                out.setdefault(t, plan)
        return out
