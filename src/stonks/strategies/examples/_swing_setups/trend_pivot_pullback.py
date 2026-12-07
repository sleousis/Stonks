"""The trend pivot pullback (R-984-1), off by default.

In an uptrend (EMA20 over EMA50), a pullback whose low comes within 1% of
an earlier confirmed swing high that the price had cleared (old
resistance as support); the trigger is a close above the prior bar's
high. Stop: under the pivot level by the stop buffer.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup, default_target
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["TrendPivotPullback"]

_NEAR = 0.01
_LOOKBACK = 60


class TrendPivotPullback(SwingSetup):
    id: ClassVar[str] = "trend_pivot_pullback"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 111

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        return frozenset({"ema:20", "ema:50", "atr:14", f"swing_high:{int(params['swing_k'])}"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h, lo = bars.close, bars.high, bars.low
        n = len(bars)
        out: dict[int, Plan] = {}
        e20, e50, atr = ind.get("ema:20"), ind.get("ema:50"), ind.get("atr:14")
        highs = ind.get(f"swing_high:{int(self.p['swing_k'])}")
        buffer = float(self.p["stop_buffer_atr"])
        for t in range(max(inputs.first, _LOOKBACK + 1), n):
            s = t - 1
            if not (e20[s] > e50[s] and c[t] > h[s]):
                continue
            levels = highs[t - _LOOKBACK : s]
            levels = levels[np.isfinite(levels)]
            near = levels[(np.abs(lo[s] - levels) <= _NEAR * levels) & (c[s] > levels)]
            if len(near) == 0:
                continue
            level = float(near.max())
            stop = level - buffer * float(atr[t]) - _NEAR * level
            plan = self.plan(
                bars, ind, t, s, stop, default_target(float(h[s]), stop), ref=float(h[s])
            )
            if plan is not None:
                out[t] = plan
        return out
