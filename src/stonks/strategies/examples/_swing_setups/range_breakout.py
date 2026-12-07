"""The range breakout setup.

The classic rules (R-895-1, R-1114-1, R-1126-1, R-1128-1, R-1130-1,
R-2924-1, R-3428-1): a horizontal range of ``range_bars`` sessions at
most ``max_range_height`` tall, touched at both boundaries at least
``min_touches`` times within ``touch_tolerance``, then a completed close
above the top on volume, at most ``max_extension`` over it. Stop
``max(lower, upper - stop_atr_mult * ATR14)`` (R-1134-1), measured target
upper plus the height (R-1140-1).

The playbook adds the breakout's trigger discipline (entry window, late
volume, strong close, maximum entry). A false breakout, a pierce that
closes back inside, never triggers. A sector ETF at its own 20 session
high on the trigger bar is evidence only (R-1136-1). A slide back under
the range's middle is the plan's structural invalidation: it cancels the
opportunity and flags a held position for review, never an exit on its
own (R-1138-1).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.features.swing import detect_range
from stonks.strategies.examples._swing_setups._base import (
    Raw,
    SwingSetup,
    collect_window,
    finite,
)
from stonks.strategies.examples._swing_setups._discipline import (
    finish,
    volume_confirmed,
    window_triggers,
)
from stonks.strategies.examples._swing_types import (
    Bars,
    Family,
    IndicatorBank,
    Plan,
    ScanInputs,
)

__all__ = ["RangeBreakout", "RangeStructure"]

_SECTOR_HIGH_BARS = 20


class RangeStructure:
    __slots__ = ("lower", "stop", "upper")

    def __init__(self, upper: float, lower: float, stop: float) -> None:
        self.upper = upper
        self.lower = lower
        self.stop = stop


def sector_confirms(sector: np.ndarray | None, t: int) -> bool | None:
    """The sector ETF closes at its 20 session closing high on bar ``t``."""
    if sector is None or t < _SECTOR_HIGH_BARS:
        return None
    window = sector[t - _SECTOR_HIGH_BARS : t]
    now = sector[t]
    if not math.isfinite(now) or np.isnan(window).all():
        return None
    return bool(now >= np.nanmax(window))


class RangeBreakout(SwingSetup):
    id: ClassVar[str] = "range_breakout"
    family: ClassVar[Family] = "breakout"
    priority: ClassVar[int] = 20
    default_on: ClassVar[bool] = True

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        rb = int(params["range_bars"])
        return frozenset({f"hh:{rb}", f"ll:{rb}", "atr:14"})

    def structure(self, bars: Bars, ind: IndicatorBank, b: int) -> RangeStructure | None:
        """The qualifying range before bar ``b`` and its stop."""
        p = self.p
        rb = int(p["range_bars"])
        if b - rb < 0:
            return None
        rng = detect_range(
            bars.high[b - rb : b],
            bars.low[b - rb : b],
            range_bars=rb,
            max_range_height=float(p["max_range_height"]),
            min_touches=int(p["min_touches"]),
            touch_tolerance=float(p["touch_tolerance"]),
        )
        atr = float(ind.get("atr:14")[b])
        if rng is None or not finite(atr, float(bars.close[b])):
            return None
        stop = max(rng.lower, rng.upper - float(p["stop_atr_mult"]) * atr)
        return RangeStructure(rng.upper, rng.lower, stop)

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        p = self.p
        out: dict[int, Plan] = {}
        if len(bars) < inputs.first + 1:
            return out
        c = bars.close
        rb = int(p["range_bars"])
        upper, lower = ind.get(f"hh:{rb}"), ind.get(f"ll:{rb}")
        ext = float(p["max_extension"])
        confirmed = volume_confirmed(bars, ind, inputs, p)
        with np.errstate(invalid="ignore", divide="ignore"):
            tight = (upper - lower) / lower <= float(p["max_range_height"])
            initial = (c > upper) & tight
        window = int(p["entry_window"])
        late = bool(p["late_volume"])
        for b in np.flatnonzero(initial).tolist():
            if b < inputs.first:
                continue
            level = float(upper[b])
            outer = level * (1 + ext)
            if window == 1 and not (c[b] <= outer and confirmed[b]):
                continue
            if not late and not confirmed[b]:
                continue
            cands = window_triggers(b, c, level, outer, confirmed, p)
            if not cands:
                continue
            rng = self.structure(bars, ind, b)
            if rng is None:
                continue

            def make(t: int, label: str, rng: RangeStructure = rng, b: int = b) -> Plan | None:
                raw = Raw(
                    setup=self.id,
                    family=self.family,
                    label=label,
                    bar=t,
                    signal_bar=b,
                    stop=rng.stop,
                    measured=rng.upper + (rng.upper - rng.lower),
                    pivot=rng.upper,
                    leg_low=rng.lower,
                    invalidation=(rng.upper + rng.lower) / 2.0,
                    evidence={
                        "sector_confirms": sector_confirms(inputs.sector_close, t),
                        "range_mid": (rng.upper + rng.lower) / 2.0,
                    },
                )
                return finish(raw, bars, ind, p)

            collect_window(out, b, cands, make)
        return out
