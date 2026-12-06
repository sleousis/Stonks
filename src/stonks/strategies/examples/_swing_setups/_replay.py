"""The stateless replay of the playbook engine (:func:`replay_plans`).

The contract of the classic replay holds:

- Replay from the latest settle point: a flat stretch of ``max_hold_bars``
  bars, all past warm-up (:func:`settle_point`).
- A position never outlives ``max_hold_bars``, and an exit bar never
  opens a new one (R-3988-1, R-3996-1).
- Plans come from bars only, so the answer does not depend on how far
  back the bars were read.

The entry gate decides each plan when the ticker is flat
(:class:`GateDecision`): a positive multiplier opens it; a block with
``occupy`` still occupies the replay until the plan's exits fire (the
classic rule, R-8-2); a block without ``occupy`` skips the bar (the
reaction-day wait, R-4004-9), so a day-2 trigger can still open. When a
bar triggers several setups, the first by priority that the gate allows
opens the position (R-1643-1, R-1900-1).

Never average down (R-555-1, R-840-1, R-897-1): an add (``allow_adds``,
R-556-1, R-896-1) needs a fresh ``pivot_retest`` or ``daily_flag`` plan
while the position is up at least 1R, and raises the stop to the add's
stop when that is higher. A gap above the maximum entry is never chased
(R-1723-1, R-668-1): the buy is a limit at the maximum entry, and the
fill check of :mod:`._exits` models it as sent. Re-entry
after a stop needs a newly qualifying plan (R-2963-1, R-3859-1). The
replay reads daily bars only; no intraday bar can repair a broken daily
setup (R-3808-1). The status walk watch, near pivot, awaiting
confirmation, confirmed, extended, invalidated (R-3201-2, R-3721-1,
R-3898-1) is :func:`watch_status`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd

from stonks.strategies.examples._swing_setups._exits import manage, review_flags
from stonks.strategies.examples._swing_types import (
    Bars,
    ClosedTrade,
    EntryGate,
    ExitInputs,
    Held,
    IndicatorBank,
    Outcome,
    Plan,
    WatchStatus,
)

__all__ = ["ADD_SETUPS", "replay_plans", "settle_point", "watch_status"]

#: Setups whose fresh plan may add to a winning position.
ADD_SETUPS = frozenset({"pivot_retest", "daily_flag"})
#: How near under the pivot a close counts as near it (the 6 Nov idea gate's 3%).
NEAR_PIVOT = 0.03
_FLAT = Outcome("flat")


def settle_point(plans: Sequence[Plan | None], max_hold: int, warm: int) -> int | None:
    """The latest bar ``s`` before the last after which the ticker is flat
    whatever came before: no plan in the ``max_hold`` bars up to ``s``, all
    of them past the warm-up of ``warm`` bars."""
    triggers = np.array([p is not None for p in plans], dtype=int)
    n = len(triggers)
    counts = np.convolve(triggers, np.ones(max_hold, dtype=int))[:n]
    lo = warm - 1 + max_hold - 1
    for s in range(n - 2, lo - 1, -1):
        if counts[s] == 0:
            return s
    return None


def _choose(i: int, plan: Plan, gate: EntryGate) -> Plan | None:
    """The plan that opens or occupies bar ``i``, or ``None`` to skip it."""
    options = (plan, *plan.alternates)
    occupying: Plan | None = None
    for option in options:
        decision = gate(i, option)
        if decision.multiplier > 0:
            return replace(option, alternates=()) if option.alternates else option
        if decision.occupy and occupying is None:
            occupying = option
    return occupying


def _month(stamp: Any) -> tuple[int, int]:
    ts = pd.Timestamp(stamp)
    return int(ts.year), int(ts.month)


def _result_r(held: Held, price: float) -> float:
    if held.risk <= 0 or not math.isfinite(price):
        return math.nan
    whole = (price - held.fill) / held.risk
    if held.partial_taken:
        share = held.partial_fraction
        at = held.partial_price if math.isfinite(held.partial_price) else held.plan.targets[0]
        part = (at - held.fill) / held.risk
        return share * part + (1 - share) * whole
    return whole


def replay_plans(
    bars: Bars,
    ind: IndicatorBank,
    plans: Sequence[Plan | None],
    gate: EntryGate,
    xin: ExitInputs,
    start: int,
    params: Mapping[str, Any],
) -> Outcome:
    """Replay positions from flat at bar ``start`` and return what happened
    on the last bar."""
    n = len(bars)
    allow_adds = bool(params["allow_adds"])
    outcome = _FLAT
    held: Held | None = None
    closed: list[ClosedTrade] = []
    pending: Plan | None = None
    for i in range(start, n):
        plan = plans[i]
        if held is not None:
            held, outcome = manage(held, i, bars, ind, xin, params)
            if (
                outcome.action == "exit"
                and outcome.held is not None
                and outcome.reason != "limit_unfilled"  # never filled: no trade
            ):
                gone = outcome.held
                closed.append(
                    ClosedTrade(
                        gone.plan.setup,
                        gone.bar,
                        i,
                        bars.stamps[i],
                        _result_r(gone, float(bars.close[i])),
                        outcome.reason,
                    )
                )
            elif (
                allow_adds
                and held is not None
                and outcome.action == "hold"
                and plan is not None
                and plan.setup in ADD_SETUPS
                and float(bars.close[i]) >= held.fill + held.risk
            ):
                held = replace(held, tranches=held.tranches + 1, stop=max(held.stop, plan.stop))
                outcome = Outcome("add", held, outcome.bars_held)
            continue
        if plan is None:
            outcome = _FLAT
            continue
        chosen = _choose(i, plan, gate)
        if chosen is None:
            outcome = _FLAT
            if i == n - 1:
                pending = plan
            continue
        held = Held(chosen, i, fill=chosen.entry, risk=chosen.risk, stop=chosen.stop)
        outcome = Outcome("enter", held, 0)
    last = n - 1
    flags: tuple[str, ...] = ()
    if outcome.long and outcome.held is not None and last >= 0:
        flags = review_flags(outcome.held, last, bars, ind, params)
    month = _month(bars.stamps[last]) if n else None
    this_month = tuple(t for t in closed if _month(t.exit_stamp) == month)
    status = watch_status(bars, ind, params, plans[max(0, n - 5) :], None) if n else None
    if pending is None and n and plans[last] is not None and outcome.action != "enter":
        pending = plans[last]
    return replace(
        outcome,
        status=status,
        pending=pending,
        closed_this_month=this_month,
        review_flags=flags,
    )


def watch_status(
    bars: Bars,
    ind: IndicatorBank,
    params: Mapping[str, Any],
    recent: Sequence[Plan | None],
    idea_gate: bool | None,
) -> WatchStatus:
    """The watch status of the last bar (R-1641-1, R-3201-1):

    - ``confirmed``: a plan triggered on the last bar;
    - ``invalidated``: a recent plan whose stop or invalidation close broke;
    - ``extended``: the close is over the base pivot by more than
      ``max_extension``;
    - ``awaiting_confirmation``: a close over the pivot without the volume;
    - ``near_pivot``: the idea gate passed, or the close is within 3% under
      the pivot;
    - ``watch`` otherwise."""
    n = len(bars)
    if n == 0:
        return "watch"
    last = n - 1
    c = float(bars.close[last])
    if recent and recent[-1] is not None:
        return "confirmed"
    for plan in recent:
        if plan is None:
            continue
        floor = plan.invalidation if math.isfinite(plan.invalidation) else plan.stop
        if c < floor:
            return "invalidated"
    pivot = float(ind.get(f"hh:{int(params['base_bars'])}")[last])
    if math.isfinite(pivot) and pivot > 0:
        if c > pivot * (1 + float(params["max_extension"])):
            return "extended"
        if c > pivot:
            return "awaiting_confirmation"
        if c >= pivot * (1 - NEAR_PIVOT):
            return "near_pivot"
    if idea_gate:
        return "near_pivot"
    return "watch"
