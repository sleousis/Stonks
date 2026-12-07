"""The pivot retest setup (R-951-1, R-1132-1, R-2870-1, R-4004-5).

It starts after an initial breakout bar ``b`` of the base or range
breakout whose volume was confirmed, even when ``b`` itself was too
extended to buy (R-1308-1, R-1718-1). Within ``retest_window`` sessions
after ``b``: a pullback bar whose low comes within ``retest_band`` of the
pivot and that closes at or above ``pivot * (1 - retest_band)`` on volume
under its mean (R-2469-1); then, in the same window, a close above the
prior bar's high on volume above its mean, back inside the original buy
zone (over the pivot and at most the original maximum entry). The retest is optional: a valid
day 1 or 2 entry never waits for it.

Stop: the retest low minus the stop buffer, never under the original
stop (R-4004-7). A close under the original stop before the trigger
cancels it. The midpoint limit option of R-1693-1 is not modelled: the
order is the maximum-entry limit of every plan.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import Raw, SwingSetup, finite, spec
from stonks.strategies.examples._swing_setups._discipline import (
    finish,
    max_entry,
    volume_confirmed,
)
from stonks.strategies.examples._swing_setups._levels import attainable_targets, tactical_stop
from stonks.strategies.examples._swing_setups.breakout import Breakout
from stonks.strategies.examples._swing_setups.range_breakout import RangeBreakout
from stonks.strategies.examples._swing_types import (
    Bars,
    Family,
    IndicatorBank,
    Plan,
    ScanInputs,
)

__all__ = ["PivotRetest"]


class PivotRetest(SwingSetup):
    id: ClassVar[str] = "pivot_retest"
    family: ClassVar[Family] = "retest"
    priority: ClassVar[int] = 40
    default_on: ClassVar[bool] = True
    prefixes: ClassVar[tuple[str, ...]] = ("retest_",)

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [
            spec("retest_window", "int", 3, (1, 5), "Sessions after the breakout for a retest."),
            spec(
                "retest_band",
                "float",
                0.02,
                (0.005, 0.05),
                "How near the pivot a retest low must come.",
            ),
        ]

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        return Breakout.needs_for(params) | RangeBreakout.needs_for(params)

    def __init__(self, params: Mapping[str, Any]) -> None:
        super().__init__(params)
        self._breakout = Breakout(params)
        self._range = RangeBreakout(params)

    def _origins(
        self, bars: Bars, ind: IndicatorBank, b: int
    ) -> tuple[float, float, float, float] | None:
        """``(pivot, stop, measured, leg_low)`` of the breakout on ``b``."""
        p = self.p
        base = self._breakout.structure(bars, b)
        if base is not None and bars.close[b] > ind.get(f"hh:{int(p['base_bars'])}")[b]:
            stop = tactical_stop(base.pivot, base.contraction_low, ind, b, p)
            return base.pivot, stop, base.pivot + (base.pivot - base.low), base.low
        rb = int(p["range_bars"])
        upper = ind.get(f"hh:{rb}")[b]
        if bars.close[b] > upper:
            rng = self._range.structure(bars, ind, b)
            if rng is not None:
                return rng.upper, rng.stop, rng.upper + (rng.upper - rng.lower), rng.lower
        return None

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        p = self.p
        out: dict[int, Plan] = {}
        n = len(bars)
        if n < inputs.first + 1:
            return out
        c, h, lo, v = bars.close, bars.high, bars.low, bars.volume
        confirmed = volume_confirmed(bars, ind, inputs, p)
        vmean = ind.get(f"vmean:{int(p['vol_window'])}")
        pivot_b = ind.get(f"hh:{int(p['base_bars'])}")
        upper = ind.get(f"hh:{int(p['range_bars'])}")
        with np.errstate(invalid="ignore"):
            initial = ((c > pivot_b) | (c > upper)) & confirmed
        window = int(p["retest_window"])
        band = float(p["retest_band"])
        buffer = float(p["stop_buffer_atr"])
        atr = ind.get("atr:14")
        for b in np.flatnonzero(initial).tolist():
            if b < inputs.first or b + 2 >= n:
                continue
            origin = self._origins(bars, ind, b)
            if origin is None:
                continue
            pivot, orig_stop, measured, leg_low = origin
            if not finite(pivot, orig_stop, measured):
                continue
            first_target = attainable_targets(
                measured, float(c[b]), ind, b, p, pivot=pivot, leg_low=leg_low
            )[0]
            zone_top = max_entry(pivot, orig_stop, first_target, float(c[b]), p)
            pulled: int | None = None
            for t in range(b + 1, min(b + window, n - 1) + 1):
                if c[t] < orig_stop:
                    break  # the original invalidation: cancelled
                if pulled is None:
                    if (
                        lo[t] <= pivot * (1 + band)
                        and c[t] >= pivot * (1 - band)
                        and v[t] < vmean[t]
                    ):
                        pulled = t
                    continue
                if c[t] > h[t - 1] and v[t] > vmean[t] and pivot < c[t] <= zone_top:
                    low = float(np.min(lo[pulled : t + 1]))
                    stop = max(low - buffer * float(atr[t]), orig_stop)
                    raw = Raw(
                        setup=self.id,
                        family=self.family,
                        label="pivot retest",
                        bar=t,
                        signal_bar=b,
                        stop=stop,
                        measured=measured,
                        pivot=pivot,
                        invalidation=orig_stop,
                        leg_low=leg_low,
                        evidence={"retest_bar": pulled},
                    )
                    plan = finish(raw, bars, ind, p)
                    if plan is not None:
                        out.setdefault(t, plan)
                    break
        return out
