"""The entry discipline every setup's raw trigger passes (:func:`finish`).

- Maximum entry (R-4004-1, R-1633-1, R-1731-1, R-1810-1, R-1851-1):
  ``min(ref * (1 + max_entry_pct), (target + k * stop) / (k + 1))`` with
  ``k = min_rr``. The source sets the pivot plus 5% as the outer reference
  and lets the stop and target room set the real maximum (R-1633-1); range
  breakouts have no fixed percentage (R-1130-1), so the second term
  usually decides. It is the highest fill that still leaves ``min_rr`` (solved
  with the costs below, so the second term is exact at any cost). A trigger
  close above it is extended, not a trigger (no chasing, R-29-2, R-1809-1,
  R-1894-1, R-2005-1). ``max_entry_pct = 0`` turns it off: the maximum
  entry is the trigger close (the classic check).
- Reward over risk (R-52-1, R-55-1, R-578-1, R-1631-1, R-1632-1,
  R-2159-1, R-2997-1, R-3003-1): ``(targets[0] - max_entry - c) /
  (max_entry - stop + c) >= min_rr`` with ``c`` the round-trip cost
  ``(max_entry + targets[0]) * rr_cost_bps / 1e4``. Under 2R fails; the
  3R preference is a ranking bonus elsewhere.
- Trend gate (R-3233-1, R-3234-1): families other than ``rebound`` and
  ``reversal`` need a close above the ``trend_gate_ema`` day EMA.
- Strong close (R-540-1, R-4004-3): breakout and retest triggers close in
  at least ``min_close_location`` of the day's range. The 0.5 is an
  assumption: the source asks for a strong close and quotes the book's
  upper quarter only as a descriptive clue (R-972-1).
- Volume (R-10-1, R-67-1, R-112-1, R-1199-1, R-4004-2): a trigger's volume
  is measured against the mean of the ``vol_window`` sessions BEFORE it;
  an early-close session never counts as volume confirmed (R-4032-1).
- Entry window (R-2115-1, R-4004-4, R-1765-1, R-2009-1): the initial
  breakout session or up to ``entry_window - 1`` sessions after it.
- The stop is structural and fixed before the entry (R-639-1, R-874-1,
  R-1848-1, R-1922-1, R-1923-1); a stop under the entry is required, so
  a setup whose invalidation cannot be stated never triggers (R-2022-1).

The same rules carry the playbook's general entry principles: a breakout
is a conditional trigger on a completed daily close, not approval, and an
extended move is never chased (R-907-1, R-1295-1, R-1307-1, R-1719-1,
R-2923-1); a maximum acceptable fill is set before the entry and the R is
measured from it and the first attainable target (R-1720-1, R-1722-1,
R-960-1); volume is read against a declared mean of earlier sessions
(R-29-4, R-1200-1, R-1984-1); a near-pivot entry in the first one or two
breakout sessions, or a constructive retest, is the timing (R-1422-1,
R-2075-1, R-2103-1, R-2767-1, R-3271-1, R-3369-1, R-3675-1); a correction
or a threshold alone is never an entry without its trigger (R-1276-1,
R-1694-1, R-3518-1); the trend gate keeps trend alignment (R-2513-1); a
trigger is the planned structure plus price and volume confirmation
(R-2493-1); each plan records its signal bar apart
from its trigger bar (R-3528-1) and its label (R-905-1); entry,
confirmation, invalidation, stop and targets are fixed in the plan before
any order (R-1675-1, R-2469-3). The research layer (fundamentals and
institutional flow, R-3665-1, R-3823-1) ranks candidates in the context
modules; no setup reads it. The scan over
the run's universe is the screener (R-3338-1); the sector priority that
orders it is the context ranking.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import Raw, finite, spec
from stonks.strategies.examples._swing_setups._levels import (
    LEVEL_CLASSIC,
    LEVEL_PARAMS,
    attainable_targets,
)
from stonks.strategies.examples._swing_types import Bars, IndicatorBank, Plan, ScanInputs

__all__ = [
    "SHARED_CLASSIC",
    "SHARED_PARAMS",
    "discipline_needs",
    "finish",
    "max_entry",
    "volume_ratio",
]

_RR_SLACK = 1e-9
#: Families whose triggers need a close above the trend EMA (C20).
_TREND_GATED = frozenset({"breakout", "retest", "trend", "pullback", "event"})
#: Families whose triggers need a strong close (C12).
_CLOSE_GATED = frozenset({"breakout", "retest"})

SHARED_PARAMS: list[ParameterSpec] = [
    spec(
        "entry_window",
        "int",
        2,
        (1, 3),
        "Sessions from the initial breakout that may trigger (1 = that session only).",
    ),
    spec(
        "late_volume",
        "bool",
        True,
        None,
        "A breakout close without volume can be confirmed by a later session in the window.",
    ),
    spec(
        "max_entry_pct",
        "float",
        0.05,
        (0.0, 0.1),
        "Outer reference over the pivot (5%, R-1633-1); the stop and target room "
        "usually sets a lower maximum. 0 keeps the classic close check.",
    ),
    spec(
        "min_close_location",
        "float",
        0.5,
        (0.0, 0.9),
        "Least close location in the day's range for breakout triggers (an "
        "assumption: the source gives no number).",
    ),
    spec(
        "early_close_rule",
        "bool",
        True,
        None,
        "A trigger on an exchange early-close session never counts as volume confirmed.",
    ),
    spec("rr_cost_bps", "float", 10.0, (0.0, 50.0), "Cost per side in the reward over risk."),
    spec(
        "trend_gate_ema",
        "int",
        200,
        (0, 250),
        "Non-rebound setups need a close above this EMA; 0 disables it.",
    ),
    *LEVEL_PARAMS,
]
SHARED_CLASSIC: dict[str, Any] = {
    "entry_window": 1,
    "late_volume": False,
    "max_entry_pct": 0.0,
    "min_close_location": 0.0,
    "rr_cost_bps": 0.0,
    "early_close_rule": False,
    "trend_gate_ema": 0,
    "resistance_lookback": 252,
    "swing_k": 5,
    "stop_buffer_atr": 0.1,
    **LEVEL_CLASSIC,
}


def discipline_needs(params: Mapping[str, Any]) -> frozenset[str]:
    from stonks.strategies.examples._swing_setups._levels import level_needs

    out = set(level_needs(params))
    out.add(f"vmean:{int(params['vol_window'])}")
    if int(params["trend_gate_ema"]) > 0:
        out.add(f"ema:{int(params['trend_gate_ema'])}")
    if float(params["min_close_location"]) > 0:
        out.add("clv")
    return frozenset(out)


def volume_ratio(bars: Bars, ind: IndicatorBank, params: Mapping[str, Any]) -> np.ndarray:
    """Each bar's volume over the mean of the sessions before it."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return bars.volume / ind.get(f"vmean:{int(params['vol_window'])}")


def volume_confirmed(
    bars: Bars, ind: IndicatorBank, inputs: ScanInputs, params: Mapping[str, Any]
) -> np.ndarray:
    """Bars whose volume meets ``vol_mult``, early-close sessions excluded."""
    with np.errstate(invalid="ignore"):
        ok = volume_ratio(bars, ind, params) >= float(params["vol_mult"])
    early = inputs.early_close
    if (
        bool(params["early_close_rule"])
        and early is not None
        and len(early) == len(ok)
        and early.any()
    ):
        ok = ok & ~early.astype(bool)
    return ok


def max_entry(
    ref: float, stop: float, target: float, entry: float, params: Mapping[str, Any]
) -> float:
    """The highest acceptable fill (C6); the trigger close when off."""
    pct = float(params["max_entry_pct"])
    if pct <= 0:
        return entry
    k = float(params["min_rr"])
    q = float(params["rr_cost_bps"]) / 1e4
    level = ref if math.isfinite(ref) else entry
    # the highest fill m with (target - m - c) / (m - stop + c) >= k, where
    # c = (m + target) * q: (target + k * stop) / (k + 1) without costs
    by_rr = (target * (1 - q - k * q) + k * stop) / ((1 + k) * (1 + q))
    return min(level * (1 + pct), by_rr)


def finish(raw: Raw, bars: Bars, ind: IndicatorBank, params: Mapping[str, Any]) -> Plan | None:
    """The plan of ``raw`` when it passes the discipline, else ``None``."""
    i = raw.bar
    entry = float(bars.close[i])
    stop = raw.stop
    if not finite(entry, stop, raw.measured):
        return None
    ema_n = int(params["trend_gate_ema"])
    if ema_n > 0 and raw.family in _TREND_GATED:
        trend = float(ind.get(f"ema:{ema_n}")[i])
        if not (entry > trend):
            return None
    min_clv = float(params["min_close_location"])
    if min_clv > 0 and raw.family in _CLOSE_GATED:
        clv = float(ind.get("clv")[i])
        if not (clv >= min_clv):
            return None
    targets = attainable_targets(
        raw.measured, entry, ind, i, params, pivot=raw.pivot, leg_low=raw.leg_low
    )
    first = targets[0]
    ref = raw.ref if math.isfinite(raw.ref) else raw.pivot
    top = max_entry(ref, stop, first, entry, params)
    if not math.isfinite(top) or entry > top:
        return None
    cost = (top + first) * float(params["rr_cost_bps"]) / 1e4
    risk = top - stop + cost
    rr = (first - top - cost) / risk if risk > 0 else -math.inf
    # a maximum entry solved from min_rr meets it up to rounding
    slack = _RR_SLACK if float(params["max_entry_pct"]) > 0 else 0.0
    if not rr >= float(params["min_rr"]) - slack:
        return None
    evidence = {**raw.evidence, "rr": rr}
    return Plan(
        setup=raw.setup,
        family=raw.family,
        label=raw.label,
        bar=i,
        signal_bar=raw.signal_bar,
        entry=entry,
        max_entry=top,
        stop=stop,
        targets=targets,
        pivot=raw.pivot,
        invalidation=raw.invalidation,
        exit_plan=raw.exit_plan,
        elder=raw.elder,
        evidence=evidence,
    )


def window_triggers(
    b: int,
    close: np.ndarray,
    level: float,
    outer: float,
    confirmed: np.ndarray,
    params: Mapping[str, Any],
) -> list[tuple[int, str]]:
    """The candidate trigger bars of an initial breakout on bar ``b`` over
    ``level`` (C3, C4), in order: ``b`` itself when its volume is
    confirmed, then each later bar in the entry window whose close is
    still over ``level``, with volume confirmed on ``b`` or
    (``late_volume``) on that bar. A close back at or under ``level`` ends
    the window; every candidate closes at most ``outer`` (the
    ``max_extension`` reference). The caller keeps ``b``'s plan and the
    first later candidate that passes the discipline."""
    out: list[tuple[int, str]] = []
    n = len(close)
    if close[b] <= outer and confirmed[b]:
        out.append((b, "initial breakout"))
    late = bool(params["late_volume"])
    for t in range(b + 1, min(b + int(params["entry_window"]), n)):
        c = close[t]
        if not (c > level):
            break
        if c > outer:
            continue
        if confirmed[b]:
            out.append((t, f"day {t - b + 1}"))
        elif late and confirmed[t]:
            out.append((t, f"day {t - b + 1}, late volume"))
    return out
