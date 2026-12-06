"""Post-earnings setups (R-838-1, R-1104-1, R-3461-1, R-3467-1, R-3469-1,
R-3470-1, R-3478-1, R-3574-1, R-4370-1), off by default.

A favourable report alone is never a trigger: the price must confirm
with a close over the reaction session's high (R-2001-1). Both read the
earnings reaction sessions (``ScanInputs.reaction_session``);
without the earnings calendar there are none and the setup never
triggers (unavailable, not a fail). The guidance part of R-4370-1 needs
data the lake lacks.

``post_earnings_mode``:

- ``continuation``: the reaction session gaps up at least 3% (an
  assumption), closes in its upper half on twice the mean volume; the
  trigger is a close above its high within 5 sessions without a close
  under its low first. Stop: the reaction low.
- ``reversal``: the reaction session gaps down at least 3%, then a close
  above the reaction session's high within 5 sessions. Stop: the lowest
  low since the reaction.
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

__all__ = ["PostEarnings"]

_GAP = 0.03
_WINDOW = 5
_VOL = 2.0


class PostEarnings(SwingSetup):
    id: ClassVar[str] = "post_earnings"
    family: ClassVar[Family] = "event"
    priority: ClassVar[int] = 119
    needs: ClassVar[frozenset[str]] = frozenset({"clv"})

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [
            spec(
                "post_earnings_mode",
                "categorical",
                "continuation",
                ["continuation", "reversal"],
                "Buy the continuation of a gap up, or the reversal of a gap down.",
            )
        ]

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        reaction = np.asarray(inputs.reaction_session, dtype=bool)
        out: dict[int, Plan] = {}
        if len(reaction) != len(bars) or not reaction.any():
            return out
        mode = str(self.p["post_earnings_mode"])
        o, c, h, lo, v = bars.open, bars.close, bars.high, bars.low, bars.volume
        vmean = ind.get(f"vmean:{int(self.p['vol_window'])}")
        with np.errstate(invalid="ignore", divide="ignore"):
            gap = o / prev(c) - 1
            if mode == "continuation":
                setup = reaction & (gap >= _GAP) & (ind.get("clv") >= 0.5) & (v >= _VOL * vmean)
            else:
                setup = reaction & (gap <= -_GAP)
        for s in np.flatnonzero(setup).tolist():
            cancel = float(lo[s]) if mode == "continuation" else np.nan
            t = close_above(c, float(h[s]), s, _WINDOW, cancel=cancel)
            if t is None or t < inputs.first:
                continue
            stop = float(lo[s]) if mode == "continuation" else float(np.min(lo[s : t + 1]))
            plan = self.plan(
                bars,
                ind,
                t,
                s,
                stop,
                default_target(float(h[s]), stop),
                ref=float(h[s]),
                evidence={"mode": mode, "gap": float(gap[s])},
            )
            if plan is not None:
                out.setdefault(t, plan)
        return out
