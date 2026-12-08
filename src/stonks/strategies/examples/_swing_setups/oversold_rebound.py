"""The oversold rebound setup (R-1168-1, R-4128-4).

The gate bar: after a correction of at least ``min_correction`` from the
``correction_bars`` session high (R-87-1, R-99-1, R-1175-1), the KDJ J
(9, 3, 3) is under zero and turning up (R-322-1, R-1080-1) with the close
at or under the middle Bollinger band (R-952-1, R-1085-1). The trigger:
a close above the gate bar's high within ``trigger_window`` sessions; a
close under the gate bar's low first cancels it (R-1177-1, R-1179-1).
Stop: the lowest low of the last ``stop_lookback`` sessions (R-1184-1).
Target: the middle band, or a higher level when the entry is already
within 1% of the middle (R-1180-1); the whole position leaves there.

The 6 Nov scan audit supersedes the 29 Oct details (C13): 63 sessions,
a rising close (``rebound_rising_close``), no band tolerance, and a
stabilisation check (``rebound_stabilize``, R-1176-1, R-1178-1, an
assumption: K rising, the low not under the prior low, and not a falling
close on rising volume). The band location is recorded as ``middle`` or
``lower`` (R-952-1, R-110-3).

The J gate is strict: the current J under zero and above the previous J
(the 10 Nov and 26 Nov rules, R-1168-1, R-1080-1). A previous negative J
followed by a positive J is a later-stage recovery, not a gate
(``rebound_j_prior`` is off by default; the 6 Nov scan record allowed it).
A gate that fired at a negative J stays live for ``trigger_window``
sessions after J crosses zero (R-4717-1).

Volume evidence, rank and report only (R-87-1): ``low_volume_ratio`` is
the volume of the bar of the lowest low in the last ``stop_lookback``
sessions over the 20 session mean before it (under 1 suggests
exhaustion), and ``rebound_volume_ratio`` the trigger bar's volume over
its mean (over 1 strengthens the case).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import Raw, SwingSetup, finite, spec
from stonks.strategies.examples._swing_setups._discipline import finish
from stonks.strategies.examples._swing_types import (
    Bars,
    Family,
    IndicatorBank,
    Plan,
    ScanInputs,
)

__all__ = ["OversoldRebound"]

_NEAR_MIDDLE = 0.01
_REBOUND_HIGH_BARS = 20


def _prev(x: np.ndarray) -> np.ndarray:
    return np.concatenate([[np.nan], x[:-1]])


class OversoldRebound(SwingSetup):
    id: ClassVar[str] = "oversold_rebound"
    family: ClassVar[Family] = "rebound"
    priority: ClassVar[int] = 30
    default_on: ClassVar[bool] = True
    prefixes: ClassVar[tuple[str, ...]] = ("rebound_", "correction_")

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [
            spec(
                "correction_bars",
                "int",
                63,
                (20, 126),
                "Sessions whose high the correction is measured from.",
            ),
            spec(
                "rebound_j_prior",
                "bool",
                False,
                None,
                "Also gate on J under zero the bar before (a later-stage recovery; off).",
            ),
            spec("rebound_rising_close", "bool", True, None, "The gate bar closes up."),
            spec(
                "rebound_stabilize",
                "bool",
                True,
                None,
                "The gate bar shows stabilisation: K up, no lower low, no heavy down close.",
            ),
        ]

    @classmethod
    def classic_values(cls) -> dict[str, Any]:
        return {
            "correction_bars": 60,
            "rebound_j_prior": False,
            "rebound_rising_close": False,
            "rebound_stabilize": False,
        }

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        out = {
            "kdj_j",
            "bb_mid:20",
            "bb_low:20",
            f"hhi:{int(params['correction_bars'])}",
            "vmean:20",
        }
        if bool(params["rebound_stabilize"]):
            out.add("kdj_k")
        return frozenset(out)

    def gates(self, bars: Bars, ind: IndicatorBank) -> np.ndarray:
        """The gate bars."""
        p = self.p
        c, lo, v = bars.close, bars.low, bars.volume
        j = ind.get("kdj_j")
        prev_j = _prev(j)
        middle = ind.get("bb_mid:20")
        high = ind.get(f"hhi:{int(p['correction_bars'])}")
        with np.errstate(invalid="ignore"):
            below = (j < 0) | (prev_j < 0) if bool(p["rebound_j_prior"]) else j < 0
            gate = (
                below
                & (j > prev_j)
                & (c <= middle * (1 + float(p["band_tolerance"])))
                & (c <= high * (1 - float(p["min_correction"])))
            )
            if bool(p["rebound_rising_close"]):
                gate &= c > _prev(c)
            if bool(p["rebound_stabilize"]):
                k_line = ind.get("kdj_k")
                gate &= (k_line > _prev(k_line)) & (lo >= _prev(lo))
                gate &= ~((c < _prev(c)) & (v > _prev(v)))
        return gate

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        p = self.p
        out: dict[int, Plan] = {}
        gates = np.flatnonzero(self.gates(bars, ind))
        if len(gates) == 0:
            return out
        c, h, lo = bars.close, bars.high, bars.low
        cl, hl, ll = c.tolist(), h.tolist(), lo.tolist()
        window = int(p["trigger_window"])
        lookback = int(p["stop_lookback"])
        middle = ind.get("bb_mid:20")
        lower = ind.get("bb_low:20")
        found: list[tuple[int, Plan]] = []
        for g in gates.tolist():
            for t in range(g + 1, min(g + window, len(cl) - 1) + 1):
                if not math.isfinite(cl[t]):
                    break
                if cl[t] > hl[g]:
                    if t >= inputs.first:
                        plan = self._plan(bars, ind, t, g, lookback, middle, lower)
                        if plan is not None:
                            found.append((t, plan))
                    break  # the first break of the gate bar's high only
                if cl[t] < ll[g]:
                    break  # cancelled
        # a later gate wins on a bar two gates trigger: keep the last per bar
        return dict(found)

    def _plan(
        self,
        bars: Bars,
        ind: IndicatorBank,
        t: int,
        g: int,
        lookback: int,
        middle: np.ndarray,
        lower: np.ndarray,
    ) -> Plan | None:
        c, h, lo = bars.close, bars.high, bars.low
        entry = float(c[t])
        stop = float(np.min(lo[t - lookback + 1 : t + 1]))
        mid = float(middle[t])
        if not finite(entry, stop, mid):
            return None
        if entry >= mid * (1 - _NEAR_MIDDLE):
            target = float(np.max(h[t - _REBOUND_HIGH_BARS + 1 : t + 1]))
        else:
            target = mid
        if not math.isfinite(target):
            return None
        location = None
        if math.isfinite(lower[g]):
            location = "lower" if c[g] <= lower[g] else "middle"
        vmean = ind.get("vmean:20")
        v = bars.volume
        low_bar = t - lookback + 1 + int(np.argmin(lo[t - lookback + 1 : t + 1]))
        with np.errstate(invalid="ignore", divide="ignore"):
            low_ratio = float(v[low_bar] / vmean[low_bar])
            day_ratio = float(v[t] / vmean[t])
        raw = Raw(
            setup=self.id,
            family=self.family,
            label="oversold rebound",
            bar=t,
            signal_bar=g,
            stop=stop,
            measured=target,
            ref=float(h[g]),
            invalidation=float(lo[g]),
            exit_plan="target_exits_all",
            evidence={
                "band_location": location,
                "low_volume_ratio": low_ratio if math.isfinite(low_ratio) else None,
                "rebound_volume_ratio": day_ratio if math.isfinite(day_ratio) else None,
            },
        )
        return finish(raw, bars, ind, self.p)
