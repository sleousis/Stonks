"""The early entry inside a base (R-1258-1, R-608-1, R-1714-1), off by
default.

Inside a qualifying base (the breakout setup's base rules) and still
under its pivot, a close above the tightest 3 bar envelope of the last 10
sessions on volume over its mean. Labelled "early entry", never a
confirmed breakout. Stop: the envelope low minus the buffer. Target: the
base pivot plus the base height.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.strategies.examples._swing_setups._base import SwingSetup
from stonks.strategies.examples._swing_setups.breakout import Breakout
from stonks.strategies.examples._swing_types import Bars, Family, IndicatorBank, Plan, ScanInputs

__all__ = ["EarlyEntry"]

_ENVELOPE, _SEARCH = 3, 10


class EarlyEntry(SwingSetup):
    id: ClassVar[str] = "early_entry"
    family: ClassVar[Family] = "breakout"
    priority: ClassVar[int] = 106
    label: ClassVar[str] = "early entry"

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        return frozenset({f"hh:{int(params['base_bars'])}", "atr:14"})

    def __init__(self, params: Mapping[str, Any]) -> None:
        super().__init__(params)
        self._base = Breakout(params)

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        p = self.p
        c, h, lo, v = bars.close, bars.high, bars.low, bars.volume
        out: dict[int, Plan] = {}
        pivot = ind.get(f"hh:{int(p['base_bars'])}")
        vmean, atr = ind.get(f"vmean:{int(p['vol_window'])}"), ind.get("atr:14")
        with np.errstate(invalid="ignore"):
            hits = (c < pivot) & (v > vmean) & (c > np.concatenate([[np.nan], h[:-1]]))
        for t in np.flatnonzero(hits).tolist():
            if t < max(inputs.first, _SEARCH + 1):
                continue
            hw = np.lib.stride_tricks.sliding_window_view(h[t - _SEARCH : t], _ENVELOPE)
            lw = np.lib.stride_tricks.sliding_window_view(lo[t - _SEARCH : t], _ENVELOPE)
            tops, bottoms = hw.max(axis=1), lw.min(axis=1)
            k = int(np.argmin((tops - bottoms) / bottoms))
            top, bottom = float(tops[k]), float(bottoms[k])
            if not c[t] > top:
                continue
            base = self._base.structure(bars, t)
            if base is None:
                continue
            stop = bottom - float(p["stop_buffer_atr"]) * float(atr[t])
            plan = self.plan(
                bars,
                ind,
                t,
                t,
                stop,
                base.pivot + (base.pivot - base.low),
                pivot=top,
                evidence={"base_pivot": base.pivot},
            )
            if plan is not None:
                out[t] = plan
        return out
