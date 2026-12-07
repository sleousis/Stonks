"""Elder's bullish divergence (R-810-1), off by default; Elder-filtered.

A new low under the previous swing low of the last 40 sessions while the
MACD histogram makes a higher low than at that swing low; the trigger is
the histogram ticking up with a close above the prior bar's high. The
daily and weekly Impulse (completed bars) must not be red, and the exit
plan ``impulse`` leaves on a red daily Impulse (R-2993-1).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import (
    SwingSetup,
    default_target,
    elder_ok,
    prev,
)
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["ElderDivergence"]

_LOOKBACK = 40


class ElderDivergence(SwingSetup):
    id: ClassVar[str] = "elder_divergence"
    family: ClassVar[Family] = "reversal"
    priority: ClassVar[int] = 117

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        k = int(params["swing_k"])
        return frozenset({"macd_hist", "impulse", "weekly_impulse", f"swing_low:{k}"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        n = len(bars)
        out: dict[int, Plan] = {}
        hist = ind.get("macd_hist")
        k = int(self.p["swing_k"])
        lows = ind.get(f"swing_low:{k}")
        with np.errstate(invalid="ignore"):
            hits = (hist > prev(hist)) & (c > prev(h))
        for t in np.flatnonzero(hits).tolist():
            if t < max(inputs.first, _LOOKBACK + 2) or t >= n:
                continue
            seg = lows[t - _LOOKBACK : t - 1]
            conf = np.flatnonzero(np.isfinite(seg))
            if len(conf) == 0:
                continue
            prior_pos = t - _LOOKBACK + int(conf[-1]) - k  # the swing low bar
            prior_low = float(lows[t - _LOOKBACK + int(conf[-1])])
            recent = slice(prior_pos + k + 1, t)
            if recent.start >= t:
                continue
            new = recent.start + int(np.argmin(lo[recent]))
            if not (lo[new] < prior_low and hist[new] > hist[prior_pos] and hist[prior_pos] < 0):
                continue
            if not elder_ok(ind, t):
                continue
            stop = float(lo[new])
            plan = self.plan(
                bars,
                ind,
                t,
                new,
                stop,
                default_target(float(h[t - 1]), stop),
                ref=float(h[t - 1]),
                exit_plan="impulse",
                elder=True,
            )
            if plan is not None:
                out[t] = plan
        return out
