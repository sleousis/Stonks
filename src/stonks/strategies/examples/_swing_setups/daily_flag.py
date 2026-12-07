"""The daily flag setup (R-158-1, R-160-1, R-161-1, R-162-1, R-163-1,
R-1792-1), the daily close version.

A thrust must span several sessions and the trigger needs volume, so an
isolated spike with a weak close never qualifies (R-3532-1).

1. The thrust (R-160-1): a rise of ``flag_thrust_min`` to
   ``flag_thrust_max`` (20% to 40%) in ``flag_thrust_bars_min`` to
   ``flag_thrust_bars_max`` (3 to 5) sessions. On the last completed
   session before the trigger: EMA10 > EMA20 > EMA50, a close above EMA20,
   ATR14 over the close above ``flag_min_atr_pct`` (3%) and a close more
   than ``flag_above_low`` (50%) above the 52 week low. Liquidity is the
   universe gate's (US numbers; the source's NSE numbers do not apply).
2. The flag (R-161-1): the last ``flag_zone_min`` to ``flag_zone_max`` (2
   to 3) sessions form a tight zone (their mean range under the thrust's,
   an assumption) closing at or above EMA20, on volume under the
   thrust's mean.
3. The trigger (R-162-1): a close above the pivot, the zone high or, on an
   inside day, the mother bar's high, on ``vol_mult`` volume, within the
   entry window. The aggressive intraday version is left out (no intraday
   bars). Stop: the zone low (R-163-1). Target: the pivot plus the
   thrust's height (the flagpole). The source's optional 1/3 at 3 to 5R
   and EMA10 trail are exit options of the shared exits.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import (
    Raw,
    SwingSetup,
    collect_window,
    finite,
    spec,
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

__all__ = ["DailyFlag"]


class DailyFlag(SwingSetup):
    id: ClassVar[str] = "daily_flag"
    family: ClassVar[Family] = "trend"
    priority: ClassVar[int] = 50
    default_on: ClassVar[bool] = True
    prefixes: ClassVar[tuple[str, ...]] = ("flag_",)
    needs: ClassVar[frozenset[str]] = frozenset(
        {"ema:10", "ema:20", "ema:50", "atr:14", "lli:252", "range"}
    )

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [
            spec("flag_thrust_min", "float", 0.20, (0.1, 0.4), "Least thrust before a flag."),
            spec("flag_thrust_max", "float", 0.40, (0.2, 0.8), "Largest thrust before a flag."),
            spec("flag_thrust_bars_min", "int", 3, (2, 5), "Fewest sessions in the thrust."),
            spec("flag_thrust_bars_max", "int", 5, (3, 10), "Most sessions in the thrust."),
            spec("flag_min_atr_pct", "float", 0.03, (0.0, 0.1), "Least ATR14 over the close."),
            spec(
                "flag_above_low",
                "float",
                0.50,
                (0.0, 2.0),
                "Least rise of the close over the 52 week low.",
            ),
            spec("flag_zone_min", "int", 2, (1, 3), "Fewest sessions in the flag zone."),
            spec("flag_zone_max", "int", 3, (2, 5), "Most sessions in the flag zone."),
        ]

    def _flag(self, bars: Bars, ind: IndicatorBank, b: int) -> tuple[float, float, float] | None:
        """``(pivot, stop, pole)`` of a flag that bar ``b`` breaks out of."""
        p = self.p
        c, h, lo, v = bars.close, bars.high, bars.low, bars.volume
        last = b - 1
        e10, e20, e50 = (ind.get(f"ema:{k}")[last] for k in (10, 20, 50))
        atr, low52 = ind.get("atr:14")[last], ind.get("lli:252")[last]
        if not finite(float(e10), float(e20), float(e50), float(atr), float(low52), float(c[last])):
            return None
        if not (e10 > e20 > e50 and c[last] > e20):
            return None
        if not (atr / c[last] > float(p["flag_min_atr_pct"])):
            return None
        if not (c[last] > low52 * (1 + float(p["flag_above_low"]))):
            return None
        rng = ind.get("range")
        ema20 = ind.get("ema:20")
        for z in range(int(p["flag_zone_min"]), int(p["flag_zone_max"]) + 1):
            zs = b - z
            end = zs - 1  # the thrust's last bar
            for m in range(int(p["flag_thrust_bars_min"]), int(p["flag_thrust_bars_max"]) + 1):
                start = end - m
                if start < 0:
                    continue
                rise = c[end] / c[start] - 1 if c[start] > 0 else np.nan
                if not (float(p["flag_thrust_min"]) <= rise <= float(p["flag_thrust_max"])):
                    continue
                zone = slice(zs, b)
                thrust = slice(start + 1, end + 1)
                if not (np.mean(rng[zone]) < np.mean(rng[thrust])):
                    continue
                if not (c[zone] >= ema20[zone]).all():
                    continue
                if not (np.mean(v[zone]) < np.mean(v[thrust])):
                    continue
                pivot = float(np.max(h[zone]))
                if z >= 2 and h[b - 1] < h[b - 2] and lo[b - 1] > lo[b - 2]:
                    pivot = float(h[b - 2])  # inside day: the mother bar's high
                return pivot, float(np.min(lo[zone])), float(c[end] - c[start])
        return None

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        p = self.p
        out: dict[int, Plan] = {}
        n = len(bars)
        if n < inputs.first + 1:
            return out
        c = bars.close
        confirmed = volume_confirmed(bars, ind, inputs, p)
        # a cheap screen: the closes of the last sessions span a thrust
        span = int(p["flag_zone_max"]) + int(p["flag_thrust_bars_max"]) + 1
        screen = np.zeros(n, dtype=bool)
        if n > span:
            win = np.lib.stride_tricks.sliding_window_view(c, span + 1)
            with np.errstate(invalid="ignore", divide="ignore"):
                screen[span:] = win.max(axis=1) / win.min(axis=1) - 1 >= float(p["flag_thrust_min"])
        ext = float(p["max_extension"])
        for b in np.flatnonzero(screen).tolist():
            if b < inputs.first or b < span + 1:
                continue
            flag = self._flag(bars, ind, b)
            if flag is None:
                continue
            pivot, stop, pole = flag
            if not c[b] > pivot:
                continue
            cands = window_triggers(b, c, pivot, pivot * (1 + ext), confirmed, p)

            def make(
                t: int,
                label: str,
                pivot: float = pivot,
                stop: float = stop,
                pole: float = pole,
                b: int = b,
            ) -> Plan | None:
                raw = Raw(
                    setup=self.id,
                    family=self.family,
                    label=f"daily flag, {label}",
                    bar=t,
                    signal_bar=b,
                    stop=stop,
                    measured=pivot + pole,
                    pivot=pivot,
                    invalidation=stop,
                )
                return finish(raw, bars, ind, p)

            collect_window(out, b, cands, make)
        return out
