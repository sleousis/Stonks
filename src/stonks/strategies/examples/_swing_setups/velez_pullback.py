"""The Velez pullback (R-1825-1, R-1826-1, R-1827-1, R-1838-1, R-1847-1),
off by default.

Three bars with lower highs and lower lows inside a constructive trend
(EMA20 over EMA50 and the close over EMA50), then a close above the prior
bar's high (on a narrowest-of-7 bar, its high is that level). Stop under
the lower of the last two lows. First target the prior swing high (the
20 session high); the exit plan ``velez`` trails prior-day lows.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import SwingSetup, default_target, spec
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["VelezPullback"]


class VelezPullback(SwingSetup):
    id: ClassVar[str] = "velez_pullback"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 101
    needs: ClassVar[frozenset[str]] = frozenset({"ema:20", "ema:50", "hh:20"})

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [spec("velez_pullback_bars", "int", 3, (2, 5), "Bars of lower highs and lows.")]

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        k = int(self.p["velez_pullback_bars"])
        c, h, lo = bars.close, bars.high, bars.low
        n = len(bars)
        out: dict[int, Plan] = {}
        e20, e50, high20 = ind.get("ema:20"), ind.get("ema:50"), ind.get("hh:20")
        with np.errstate(invalid="ignore"):
            lower = (h[1:] < h[:-1]) & (lo[1:] < lo[:-1])
            run = np.zeros(n, dtype=int)
            for i in range(1, n):
                run[i] = run[i - 1] + 1 if lower[i - 1] else 0
            trend = (e20 > e50) & (c > e50)
        for t in range(max(inputs.first, k + 1), n):
            s = t - 1
            if run[s] < k or not trend[s] or not c[t] > h[s]:
                continue
            stop = float(min(lo[s], lo[t]))
            target = float(high20[s - k + 1]) if np.isfinite(high20[s - k + 1]) else np.nan
            plan = self.plan(
                bars,
                ind,
                t,
                s,
                stop,
                target if target > c[t] else default_target(float(h[s]), stop),
                ref=float(h[s]),
                exit_plan="velez",
            )
            if plan is not None:
                out[t] = plan
        return out
