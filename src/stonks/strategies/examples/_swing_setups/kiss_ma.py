"""Kiss of the moving average (R-866-1, R-868-1), off by default.

Landry's averages (R-973-1): daylight means the whole bar, its low, is
over the average. At least 10 daylight sessions (lows over the 10 day SMA), then a session
whose low touches it; the trigger is a close above that session's high
within two sessions. Stop: the touch low. The 5 session variant after a
major low is not modelled (no definition of a major low).
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import (
    SwingSetup,
    close_above,
    default_target,
    prev,
    spec,
)
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["KissMa"]


class KissMa(SwingSetup):
    id: ClassVar[str] = "kiss_ma"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 108
    needs: ClassVar[frozenset[str]] = frozenset({"sma:10"})

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [spec("kiss_ma_daylight", "int", 10, (3, 20), "Sessions with lows over the SMA.")]

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        need = int(self.p["kiss_ma_daylight"])
        c, h, lo = bars.close, bars.high, bars.low
        n = len(bars)
        out: dict[int, Plan] = {}
        sma = ind.get("sma:10")
        with np.errstate(invalid="ignore"):
            above = lo > sma
        run = np.zeros(n, dtype=int)
        for i in range(n):
            run[i] = run[i - 1] + 1 if (i > 0 and above[i]) else int(above[i])
        with np.errstate(invalid="ignore"):
            touch = (lo <= sma) & (prev(run.astype(float)) >= need) & (c >= sma)
        for s in np.flatnonzero(touch).tolist():
            t = close_above(c, float(h[s]), s, 2, cancel=float(lo[s]))
            if t is None or t < inputs.first:
                continue
            stop = float(lo[s])
            plan = self.plan(
                bars, ind, t, s, stop, default_target(float(h[s]), stop), ref=float(h[s])
            )
            if plan is not None:
                out.setdefault(t, plan)
        return out
