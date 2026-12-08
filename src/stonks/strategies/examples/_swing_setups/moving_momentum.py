"""Moving momentum (R-74-1), off by default.

In an uptrend (SMA20 over SMA150), the slow stochastic (14, 3, an
assumption) dips under 20 within the last 5 sessions, then the MACD
histogram turns positive: the trigger. Stop: the 10 session low.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup, default_target, prev
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["MovingMomentum"]

_OVERSOLD = 20.0
_RECENT = 5


class MovingMomentum(SwingSetup):
    id: ClassVar[str] = "moving_momentum"
    family: ClassVar[Family] = "pullback"
    priority: ClassVar[int] = 113
    needs: ClassVar[frozenset[str]] = frozenset(
        {"sma:20", "sma:150", "stoch_k", "macd_hist", "ll:10"}
    )

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        c, h = bars.close, bars.high
        out: dict[int, Plan] = {}
        s20, s150 = ind.get("sma:20"), ind.get("sma:150")
        k, hist, low10 = ind.get("stoch_k"), ind.get("macd_hist"), ind.get("ll:10")
        with np.errstate(invalid="ignore"):
            dipped = (
                np.convolve((k < _OVERSOLD).astype(int), np.ones(_RECENT, dtype=int))[: len(c)] > 0
            )
            hits = (s20 > s150) & (hist > 0) & (prev(hist) <= 0) & dipped
        for t in np.flatnonzero(hits).tolist():
            if t < inputs.first:
                continue
            stop = float(low10[t])
            plan = self.plan(
                bars, ind, t, t, stop, default_target(float(c[t]), stop), ref=float(h[t])
            )
            if plan is not None:
                out[t] = plan
        return out
