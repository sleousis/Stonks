"""Exits of a held position, one completed bar at a time (:func:`manage`).

The order on each bar:

1. Fill check, on the first bar after the trigger (R-1851-1, R-1896-1,
   R-3003-1, R-1810-1): with ``max_fill_policy=exit`` an open above the
   maximum entry closes the position, "extended, no chase". With
   ``r_from_fill`` the fill is that open and R is measured from it
   (R-1766-1, R-1897-1).
2. Stop (R-8-2, R-534-1, R-639-1, R-3953-1, R-4004-6, R-4004-8):
   ``intraday`` when the low touches it, ``close`` on a completed close
   under it. Nothing delays a triggered stop, and a stop is never widened
   (R-880-1, R-1311-1).
3. The rebound's target exits everything (``target_exits_all``, R-1180-1).
4. Max hold: a position never outlives ``max_hold_bars``.
5. Earnings (R-1770-1, R-3444-1): with ``earnings_hold=exit`` sell when
   the reaction session is one or two sessions ahead, so the next-open
   fill comes before it.
6. Impulse red, for Elder-filtered plans only (R-2993-1, R-808-1).
7. Partial at ``targets[0]`` or at ``partial_r`` R, once (R-29-3, R-98-1,
   R-111-2, R-882-1, R-1138-1).
8. Breakeven once up 1R (``breakeven_at_1r``, R-898-1, R-1309-1).
9. Trail (R-111-2, R-1852-1, R-899-1, R-1828-1): ``ema`` (a close under
   the trailing EMA), ``higher_low`` (the stop rises to each new confirmed
   swing low) or ``prior_day_low`` (the stop rises to the prior day's
   low); after the partial, and before it once up 1R for the breakout and
   retest families. Stops only ratchet up. The Velez plan always trails
   prior-day lows (R-1828-1).
10. Failed breakout (R-1001-1, R-1282-1, R-1677-1, R-2871-1, R-3426-1): a
    close under the pivot on volume above its mean.
11. Time stop (R-1899-1, R-3160-1): after ``time_stop_bars`` a trade at or
    under its fill is closed; a predeclared review only (R-78-1).

Review flags cause no exit (R-69-1, R-88-1, R-1087-1, R-1150-1, R-3235-1,
R-2854-1: an RSI over 70 is never an exit, R-1853-1: a gap up is never an
exit on its own): see :func:`review_flags`.

The exits carry the playbook's management principles: a predeclared plan
is followed, winners run under the trail and are not sold for comfort
(R-842-1, R-1726-1, R-1898-1, R-3533-1, R-1811-1: the partial sells
``partial_fraction`` at the first target, which caps at resistance); a
failed breakout back into the base or a rejection under resistance is
an exit (R-343-1, R-1252-1, R-1440-1); an invalidated trade leaves even
when the business case remains (R-1678-1, R-3310-1, R-3507-1, R-3682-1,
R-3791-1); a normal pullback inside valid structure is not a failure,
and no momentum indicator forces an exit (R-3531-1, R-2925-1); the review
point is the setup's time stop, not a forced 3 to 5 day exit (R-996-1,
R-3161-1); whether a stop needs an intraday breach or a close is the
``stop_trigger`` switch (R-3004-1). Distribution and exhaustion signs
(R-1425-1, R-1842-1) are review flags. Every closed trade is recorded
with its setup, exit reason and result in R (R-1855-1, R-2668-1).
Casey Stubbs's trend-failure reversal is a separate optional study the
source never defines fully (R-2934-1): not built.

With every exit switch at its classic value, :func:`manage` gives the
classic engine's ``_manage`` result.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import numpy as np

from stonks.core.params import ParameterSpec
from stonks.strategies.examples._swing_setups._base import spec
from stonks.strategies.examples._swing_types import (
    Bars,
    ExitInputs,
    Held,
    IndicatorBank,
    Outcome,
)

__all__ = ["EXIT_CLASSIC", "EXIT_PARAMS", "exit_needs", "manage", "review_flags"]

#: Families whose positions trail once up 1R and fail back under the pivot.
PIVOT_FAMILIES = frozenset({"breakout", "retest"})
#: Sessions ahead of the reaction session at which a held name is sold.
EARNINGS_EXIT_SESSIONS = 2

EXIT_PARAMS: list[ParameterSpec] = [
    spec(
        "stop_trigger",
        "categorical",
        "intraday",
        ["close", "intraday"],
        "Stop on a low that touches it, or on a completed close under it.",
    ),
    spec(
        "max_fill_policy",
        "categorical",
        "exit",
        ["exit", "ignore"],
        "Buy as a limit at the maximum entry and drop a fill that opens above it.",
    ),
    spec("r_from_fill", "bool", True, None, "Measure R from the fill, not the trigger close."),
    spec(
        "earnings_hold",
        "categorical",
        "exit",
        ["exit", "hold"],
        "Sell before the earnings reaction session, or hold through it.",
    ),
    spec(
        "partial_at",
        "categorical",
        "target",
        ["target", "r_multiple"],
        "Partial sale at the first target or at partial_r R.",
    ),
    spec("partial_r", "float", 2.0, (1.0, 5.0), "R multiple of the partial sale option."),
    spec(
        "trail_mode",
        "categorical",
        "ema",
        ["ema", "higher_low", "prior_day_low"],
        "How the stop trails: the EMA close, higher swing lows, or the prior day's low.",
    ),
    spec("allow_adds", "bool", False, None, "Add on a fresh retest or flag while up 1R."),
]
EXIT_CLASSIC: dict[str, Any] = {
    "stop_trigger": "close",
    "max_fill_policy": "ignore",
    "r_from_fill": False,
    "earnings_hold": "hold",
    "partial_at": "target",
    "partial_r": 2.0,
    "trail_mode": "ema",
    "allow_adds": False,
}


def exit_needs(params: Mapping[str, Any]) -> frozenset[str]:
    out = {f"vmean:{int(params['vol_window'])}", f"ema:{int(params['trail_ema'])}"}
    if str(params["trail_mode"]) == "higher_low":
        out.add(f"swing_low:{int(params['swing_k'])}")
    return frozenset(out)


def manage(
    held: Held,
    i: int,
    bars: Bars,
    ind: IndicatorBank,
    xin: ExitInputs,
    params: Mapping[str, Any],
) -> tuple[Held | None, Outcome]:
    """One completed bar ``i`` of a held position."""
    p = params
    plan = held.plan
    n_held = i - held.bar
    max_hold = int(p["max_hold_bars"])
    c = float(bars.close[i])

    def leave(reason: str, h: Held = held) -> tuple[None, Outcome]:
        return None, Outcome("exit", h, n_held, reason)

    if n_held == 1:
        o = float(bars.open[i])
        if str(p["max_fill_policy"]) == "exit" and math.isfinite(o) and o > plan.max_entry:
            return leave("over_max_entry")
        if bool(p["r_from_fill"]) and math.isfinite(o) and o > held.stop:
            held = replace(held, fill=o, risk=o - plan.stop)

    if not math.isfinite(c):
        # no close, no price rule; the max hold still ends the trade
        if n_held >= max_hold:
            return leave("max_hold")
        return held, Outcome("hold", held, n_held)

    up_1r = held.up_1r or bool(c >= held.fill + held.risk)
    stop = held.stop
    if bool(p["breakeven_at_1r"]) and up_1r:
        stop = max(stop, held.fill)
    if str(p["stop_trigger"]) == "intraday":
        low = float(bars.low[i])
        if (math.isfinite(low) and low <= held.stop) or c < held.stop:
            return leave("stop")
    elif c < held.stop:
        return leave("stop")
    target = plan.targets[0]
    if plan.exit_plan == "target_exits_all" and c >= target:
        return leave("target")
    if n_held >= max_hold:
        return leave("max_hold")
    if str(p["earnings_hold"]) == "exit":
        ahead = float(xin.sessions_to_reaction[i])
        if 1 <= ahead <= EARNINGS_EXIT_SESSIONS:
            return leave("earnings")
    if plan.elder and plan.exit_plan == "impulse":
        imp = float(ind.get("impulse")[i])
        if imp < 0:
            return leave("impulse_red")
    if not held.partial_taken:
        if str(p["partial_at"]) == "r_multiple":
            reached = c >= held.fill + float(p["partial_r"]) * held.risk
        else:
            reached = c >= target
        if reached:
            moved = replace(held, partial_taken=True, up_1r=up_1r, stop=stop)
            return moved, Outcome("partial", moved, n_held)
    mode = "prior_day_low" if plan.exit_plan == "velez" else str(p["trail_mode"])
    trailing = held.partial_taken or (plan.family in PIVOT_FAMILIES and up_1r)
    if plan.exit_plan == "velez":
        trailing = True
    if trailing:
        if mode == "ema":
            ema = float(ind.get(f"ema:{int(p['trail_ema'])}")[i])
            if math.isfinite(ema) and c < ema:
                return leave("trail")
        elif mode == "prior_day_low":
            stop = max(stop, float(bars.low[i])) if math.isfinite(bars.low[i]) else stop
        elif mode == "higher_low":
            lows = ind.get(f"swing_low:{int(p['swing_k'])}")[held.bar : i + 1]
            found = lows[np.isfinite(lows)]
            if len(found) and float(found[-1]) < c:
                stop = max(stop, float(found[-1]))
    if plan.family in PIVOT_FAMILIES:
        v = float(bars.volume[i])
        vmean = float(ind.get(f"vmean:{int(p['vol_window'])}")[i])
        if c < plan.pivot and math.isfinite(vmean) and math.isfinite(v) and v > vmean:
            return leave("failed_breakout")
    if n_held >= int(p["time_stop_bars"]) and c <= held.fill:
        return leave("time_stop")
    if up_1r != held.up_1r or stop != held.stop:
        held = replace(held, up_1r=up_1r, stop=stop)
    return held, Outcome("hold", held, n_held)


def review_flags(
    held: Held, i: int, bars: Bars, ind: IndicatorBank, params: Mapping[str, Any]
) -> tuple[str, ...]:
    """Review flags on bar ``i`` of a held position; none of them exits."""
    flags: list[str] = []
    if i < 1:
        return ()
    c, h, lo, v = bars.close, bars.high, bars.low, bars.volume
    k_line, d_line = ind.get("kdj_k"), ind.get("kdj_d")
    if k_line[i - 1] > 80 and d_line[i - 1] > 80 and k_line[i] < d_line[i] <= d_line[i - 1]:
        flags.append("kdj_high_cross")  # R-1087-1
    window = min(20, i)
    prior_high = float(np.nanmax(h[i - window : i]))
    vmean = float(ind.get(f"vmean:{int(params['vol_window'])}")[i])
    if h[i] > prior_high and math.isfinite(vmean) and v[i] < vmean:
        flags.append("new_high_low_volume")  # R-88-1
    target = held.plan.targets[0]
    if (
        math.isfinite(target)
        and abs(c[i] - target) <= 0.02 * target
        and math.isfinite(vmean)
        and v[i] > 1.5 * vmean
        and (h[i] - lo[i]) <= float(ind.get("atr:14")[i]) * 0.5
    ):
        flags.append("churn_near_target")  # R-1150-1
    ema8 = float(ind.get("ema:8")[i])
    if math.isfinite(ema8) and c[i] < ema8:
        flags.append("lost_ema8")  # R-3235-1
    atr = float(ind.get("atr:14")[i])
    if (
        math.isfinite(atr)
        and (h[i] - lo[i]) > 2 * atr
        and float(ind.get("clv")[i]) < 0.5
        and c[i] > held.fill
    ):
        flags.append("exhaustion_bar")  # R-69-1
    return tuple(flags)
