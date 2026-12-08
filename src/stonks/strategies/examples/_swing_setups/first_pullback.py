"""The first pullback after a breakout (R-1886-1), off by default.

A confirmed breakout (a close over the base pivot on volume) 4 to 15
sessions back (an assumption: the book's first pullback is structural,
not a one to three session event); a controlled pullback toward the pivot
or the 21 day EMA on volume under its mean, never closing under the pivot
by more than the stop buffer; then a close above the prior bar's high.
Stop: the pullback low minus the buffer. A support touch alone is never
a trigger. Labelled "first pullback", never an initial breakout.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import SwingSetup, default_target, spec
from stonks.strategies.examples._swing_setups._discipline import volume_confirmed
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["FirstPullback"]


class FirstPullback(SwingSetup):
    id: ClassVar[str] = "first_pullback"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 100

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [
            spec(
                "first_pullback_min_bars", "int", 4, (2, 10), "Fewest sessions since the breakout."
            ),
            spec(
                "first_pullback_max_bars", "int", 15, (5, 30), "Most sessions since the breakout."
            ),
            spec(
                "first_pullback_band", "float", 0.02, (0.0, 0.05), "How near support the low comes."
            ),
        ]

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        return frozenset({f"hh:{int(params['base_bars'])}", "ema:21", "atr:14"})

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        p = self.p
        c, h, lo, v = bars.close, bars.high, bars.low, bars.volume
        n = len(bars)
        out: dict[int, Plan] = {}
        pivot = ind.get(f"hh:{int(p['base_bars'])}")
        ema21, atr = ind.get("ema:21"), ind.get("atr:14")
        vmean = ind.get(f"vmean:{int(p['vol_window'])}")
        confirmed = volume_confirmed(bars, ind, inputs, p)
        with np.errstate(invalid="ignore"):
            breakouts = np.flatnonzero((c > pivot) & confirmed)
        lo_bars, hi_bars = int(p["first_pullback_min_bars"]), int(p["first_pullback_max_bars"])
        band, buffer = float(p["first_pullback_band"]), float(p["stop_buffer_atr"])
        for b in breakouts.tolist():
            level = float(pivot[b])
            for t in range(b + lo_bars, min(b + hi_bars, n - 1) + 1):
                if t < inputs.first:
                    continue
                if not (c[b + 1 : t + 1] >= level - buffer * atr[t]).all():
                    break  # a close through the pivot: the structure failed
                seg = slice(b + 1, t)
                if t - b < 2 or not (np.mean(v[seg]) < vmean[t]):
                    continue
                low = float(np.min(lo[seg]))
                support = max(level, float(ema21[t - 1]))
                if not (low <= support * (1 + band)):
                    continue
                if c[t] > h[t - 1]:
                    stop = low - buffer * float(atr[t])
                    top = float(np.max(h[b:t]))
                    plan = self.plan(
                        bars,
                        ind,
                        t,
                        b,
                        stop,
                        max(top, default_target(float(h[t - 1]), stop)),
                        pivot=level,
                        ref=float(h[t - 1]),
                    )
                    if plan is not None:
                        out.setdefault(t, plan)
                    break
        return out
