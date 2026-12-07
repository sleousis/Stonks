"""The base breakout (VCP) setup.

The classic rules (R-29-1, R-42-1, R-97-1, R-2104-1, R-2642-1): the
eight-condition Trend Template, a base of ``base_bars`` sessions at most
``max_base_depth`` deep whose volume dries up, then a close above the
pivot (the base's highest high) on ``vol_mult`` times the mean volume of
the sessions before it (R-86-1), at most ``max_extension`` over it.

The playbook adds:

- ``vcp_mode=swings`` (R-109-1, R-2585-1): 2 to 5 real contractions from
  swing pivots, each shallower than the one before, with rising lows; the
  last at most ``max_last_contraction``. ``thirds`` is the classic check
  (three fixed thirds).
- The entry window and late volume (R-2115-1, R-4004-4, R-112-1): see
  :func:`_discipline.window_triggers`.
- The RS line at a new high is evidence and ranks (R-41-1, R-110-1,
  R-2778-2) unless ``require_rs_high`` makes it a gate (classic). It is
  measured against the index and, when known, the sector ETF.
- The tactical stop and the resistance-capped targets of :mod:`._levels`.
- The base's span in weeks and its first date are evidence (R-2600-1: the
  base is judged on the weekly scale, the pivot on the daily).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from stonks.core.params import ParameterSpec
from stonks.features.swing import detect_base, trend_template
from stonks.features.swing_patterns import contractions
from stonks.strategies.examples._swing_setups._base import (
    WARM_BARS,
    Raw,
    SwingSetup,
    TwoGenMemo,
    collect_window,
    finite,
    spec,
    warm_bars,
)
from stonks.strategies.examples._swing_setups._discipline import (
    finish,
    volume_confirmed,
    window_triggers,
)
from stonks.strategies.examples._swing_setups._levels import tactical_stop
from stonks.strategies.examples._swing_types import (
    Bars,
    Family,
    IndicatorBank,
    Plan,
    ScanInputs,
)

__all__ = ["BaseStructure", "Breakout", "rs_line_high", "rs_line_leads", "template_gates"]

_DRY_UP_BARS = 50
_TEMPLATE_KEYS = (
    "price_above_sma150_sma200",
    "sma150_above_sma200",
    "sma200_rising",
    "sma50_above_sma150_sma200",
    "price_above_sma50",
    "above_52w_low",
    "near_52w_high",
)


def rs_line_high(
    close: np.ndarray, other: np.ndarray | None, t: int, first: int, base_bars: int
) -> bool | None:
    """The RS line (close over ``other`` on the bars where both exist) has
    its 52 week high in the base or on bar ``t`` (the classic check, from
    the bars ``max(first, t + 1 - 252)`` to ``t``). ``None`` when there is
    no ``other`` series."""
    if other is None:
        return None
    lo = max(first, t + 1 - WARM_BARS)
    c = close[lo : t + 1]
    i = other[lo : t + 1]
    with np.errstate(invalid="ignore"):
        keep = ~np.isnan(c) & ~np.isnan(i) & (i > 0)
    if len(keep) == 0 or not keep[-1]:
        return False
    rs = c[keep] / i[keep]
    pos = np.flatnonzero(keep)
    recent = rs[pos >= len(c) - 1 - base_bars]
    return bool(recent.max() >= rs.max())


def template_gates(params: Mapping[str, Any]) -> bool:
    """Whether the Trend Template (and its RS rank) gates breakouts: only
    with ``require_trend_template`` and ``minervini_mode=combined``. The
    playbook assesses Minervini separately (Src 26 Nov, 22 Nov, 3 Nov:
    R-57-1, R-110-1, R-1154-1, R-2159-1); the 27 Sep combined shortlist
    (R-2117-1) is the ``combined`` option."""
    return bool(params["require_trend_template"]) and (
        str(params.get("minervini_mode", "combined")) == "combined"
    )


def rs_line_leads(
    close: np.ndarray,
    high: np.ndarray,
    other: np.ndarray | None,
    b: int,
    first: int,
    base_bars: int,
) -> bool | None:
    """The RS line made a new 52 week high inside the base, after the
    base's price pivot and before the breakout bar ``b`` (R-41-1, R-115-1:
    RS leads price). ``None`` without ``other``."""
    if other is None:
        return None
    start = max(first, b - base_bars)
    if b - 1 <= start:
        return None
    pivot_bar = start + int(np.nanargmax(high[start:b]))
    lo = max(first, b - WARM_BARS)
    c = close[lo:b]
    i = other[lo:b]
    with np.errstate(invalid="ignore", divide="ignore"):
        rs = np.where((i > 0) & ~np.isnan(c), c / i, np.nan)
    upto = pivot_bar - lo + 1
    before, after = rs[:upto], rs[upto:]
    if np.isnan(before).all() or len(after) == 0 or np.isnan(after).all():
        return False
    return bool(np.nanmax(after) >= np.nanmax(before))


class BaseStructure:
    """The base before a breakout bar: its pivot, low, last contraction
    low and whether it qualifies (shape, dry-up and the Trend Template)."""

    __slots__ = ("contraction_low", "contractions", "low", "pivot")

    def __init__(self, pivot: float, low: float, contraction_low: float, count: int) -> None:
        self.pivot = pivot
        self.low = low
        self.contraction_low = contraction_low
        self.contractions = count


class Breakout(SwingSetup):
    id: ClassVar[str] = "breakout"
    family: ClassVar[Family] = "breakout"
    priority: ClassVar[int] = 10
    default_on: ClassVar[bool] = True
    prefixes: ClassVar[tuple[str, ...]] = ("vcp_",)

    @classmethod
    def params(cls) -> list[ParameterSpec]:
        return [
            spec(
                "vcp_mode",
                "categorical",
                "swings",
                ["swings", "thirds"],
                "Base contractions from swing pivots, or three fixed thirds (classic).",
            ),
            spec("vcp_min_contractions", "int", 2, (1, 4), "Fewest contractions in a VCP."),
            spec("vcp_max_contractions", "int", 5, (3, 8), "Most contractions in a VCP."),
        ]

    @classmethod
    def classic_values(cls) -> dict[str, Any]:
        return {"vcp_mode": "thirds", "vcp_min_contractions": 2, "vcp_max_contractions": 5}

    @classmethod
    def needs_for(cls, params: Mapping[str, Any]) -> frozenset[str]:
        return frozenset({f"hh:{int(params['base_bars'])}"})

    def __init__(self, params: Mapping[str, Any]) -> None:
        super().__init__(params)
        self._warm = warm_bars(int(params["sma200_rising_bars"]))
        self._memo = TwoGenMemo()

    # ---- structure -------------------------------------------------------------------

    def structure(self, bars: Bars, b: int) -> BaseStructure | None:
        """The qualifying base before bar ``b`` and the Trend Template on
        ``b``, memoized on the exact bar values they read."""
        p = self.p
        first = b - self._warm + 1
        if first < 0:
            return None
        base_bars = int(p["base_bars"])
        lo = max(0, b - max(base_bars, _DRY_UP_BARS))
        key = TwoGenMemo.key(
            bars.high[first : b + 1],
            bars.low[first : b + 1],
            bars.close[first : b + 1],
            bars.volume[lo:b],
        )
        hit, value = self._memo.get(key)
        if hit:
            return value
        return self._memo.put(key, self._structure(bars, b, first, lo))

    def _structure(self, bars: Bars, b: int, first: int, lo: int) -> BaseStructure | None:
        p = self.p
        base_bars = int(p["base_bars"])
        base = detect_base(
            bars.high[lo:b],
            bars.low[lo:b],
            bars.close[lo:b],
            bars.volume[lo:b],
            base_bars=base_bars,
            max_base_depth=float(p["max_base_depth"]),
            max_last_contraction=float(p["max_last_contraction"]),
        )
        if base is None or not base.volume_dry:
            return None
        contraction_low = base.last_contraction_low
        count = 3
        if str(p["vcp_mode"]) == "swings":
            found = contractions(
                bars.high[b - base_bars : b], bars.low[b - base_bars : b], int(p["swing_k"])
            )
            count = len(found)
            if not (int(p["vcp_min_contractions"]) <= count <= int(p["vcp_max_contractions"])):
                return None
            depths = [x.depth for x in found]
            lows = [x.low for x in found]
            if any(d2 >= d1 for d1, d2 in zip(depths, depths[1:], strict=False)):
                return None
            if any(l2 <= l1 for l1, l2 in zip(lows, lows[1:], strict=False)):
                return None
            if depths[-1] > float(p["max_last_contraction"]):
                return None
            contraction_low = lows[-1]
        elif not base.contracting:
            return None
        if template_gates(p):
            result = trend_template(
                pd.Series(bars.close[first : b + 1]),
                pd.Series(bars.high[first : b + 1]),
                pd.Series(bars.low[first : b + 1]),
                None,
                min_above_low=float(p["min_above_low"]),
                max_below_high=float(p["max_below_high"]),
                sma200_rising_bars=int(p["sma200_rising_bars"]),
            )
            if not all(result.checks[k] is True for k in _TEMPLATE_KEYS):
                return None
        if not finite(base.pivot, base.low, contraction_low):
            return None
        return BaseStructure(base.pivot, base.low, contraction_low, count)

    # ---- scan -----------------------------------------------------------------------

    def scan(self, bars: Bars, ind: IndicatorBank, inputs: ScanInputs) -> dict[int, Plan]:
        p = self.p
        n = len(bars)
        out: dict[int, Plan] = {}
        if n < inputs.first + 1:
            return out
        c = bars.close
        pivot = ind.get(f"hh:{int(p['base_bars'])}")
        ext = float(p["max_extension"])
        confirmed = volume_confirmed(bars, ind, inputs, p)
        with np.errstate(invalid="ignore"):
            initial = c > pivot
        window = int(p["entry_window"])
        late = bool(p["late_volume"])
        for b in np.flatnonzero(initial).tolist():
            if b < inputs.first:
                continue
            level = float(pivot[b])
            outer = level * (1 + ext)
            # cheap filters before the base: some bar in the window could trigger
            if window == 1 and not (c[b] <= outer and confirmed[b]):
                continue
            if not late and not confirmed[b]:
                continue
            cands = window_triggers(b, c, level, outer, confirmed, p)
            if not cands:
                continue
            base = self.structure(bars, b)
            if base is None:
                continue
            stop = tactical_stop(base.pivot, base.contraction_low, ind, b, p)
            measured = base.pivot + (base.pivot - base.low)

            def make(
                t: int,
                label: str,
                base: BaseStructure = base,
                stop: float = stop,
                measured: float = measured,
                b: int = b,
            ) -> Plan | None:
                return self._plan(bars, ind, inputs, t, b, label, base, stop, measured)

            collect_window(out, b, cands, make)
        return out

    def _plan(
        self,
        bars: Bars,
        ind: IndicatorBank,
        inputs: ScanInputs,
        t: int,
        b: int,
        label: str,
        base: BaseStructure,
        stop: float,
        measured: float,
    ) -> Plan | None:
        p = self.p
        base_bars = int(p["base_bars"])
        first = t - self._warm + 1
        if first < 0:
            return None
        index = inputs.index_close if str(p["index_ticker"]) else None
        rs_index = rs_line_high(bars.close, index, t, first, base_bars)
        if bool(p["require_rs_high"]) and str(p["index_ticker"]) and not rs_index:
            return None
        rs_sector = rs_line_high(bars.close, inputs.sector_close, t, first, base_bars)
        # R-41-1, R-115-1: the RS line leads when it made its high while
        # price was still in the base, before the breakout bar
        rs_leads = rs_line_leads(bars.close, bars.high, index, b, first, base_bars)
        raw = Raw(
            setup=self.id,
            family=self.family,
            label=label,
            bar=t,
            signal_bar=b,
            stop=stop,
            measured=measured,
            pivot=base.pivot,
            leg_low=base.low,
            evidence={
                "rs_line_high": rs_index,
                "rs_line_leads": rs_leads,
                "rs_line_high_sector": rs_sector,
                "contractions": base.contractions,
                "base_start": bars.stamps[max(0, b - base_bars)],
                "base_weeks": round(base_bars / 5, 1),
                "base_depth": (base.pivot - base.low) / base.pivot if base.pivot else math.nan,
            },
        )
        return finish(raw, bars, ind, p)
