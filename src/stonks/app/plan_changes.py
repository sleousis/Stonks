"""Which changes to a real-money plan need a fresh second factor
(REQ-LEAD-PLAN-8).

Putting more money at stake on a real-money plan needs a second factor
verified in the last few minutes, in the web app: making the plan, raising
its amount, buying more often, changing its mix, its currency or its
portfolio, and moving it to Automatic (resuming an Automatic plan too).
Pausing, lowering, buying less often, asking first again or ending it never
does (P40: reducing risk is always free). The same rule holds for follows
(REQ-ACCT-SUB-6, ``app/subscriptions.py``).

A plan on a simulated portfolio or as reminders only never asks: no real
money moves. The plan service calls :func:`require_plan_change` before it
saves a new version. :func:`step_up_reasons` names each reason in plain
words, for the console's prompt and the audit row.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal

__all__ = ["PlanActs", "PlanSnapshot", "require_plan_change", "step_up_reasons"]

#: How a plan acts on a due date: Remind me, Ask me first, Automatic.
PlanActs = Literal["remind", "ask", "auto"]

#: Due dates per year for each schedule.
_PER_YEAR = {"weekly": 52, "monthly": 12, "quarterly": 4}


@dataclass(frozen=True)
class PlanSnapshot:
    """What a plan version puts at stake."""

    portfolio_id: str
    amount: float
    currency: str
    cadence: str
    #: A fixed mix (ticker to its share) or the id of one followed strategy.
    target: Mapping[str, float] | str = field(default_factory=dict[str, float])
    acts: PlanActs = "remind"
    #: False while the plan is paused.
    active: bool = True


def _same_target(a: Mapping[str, float] | str, b: Mapping[str, float] | str) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    if {k.upper() for k in a} != {k.upper() for k in b}:
        return False
    left = {k.upper(): v for k, v in a.items()}
    return all(math.isclose(left[k.upper()], v, abs_tol=1e-9) for k, v in b.items())


def step_up_reasons(
    before: PlanSnapshot | None, after: PlanSnapshot | None, *, real_money: bool
) -> tuple[str, ...]:
    """Why the change from ``before`` to ``after`` needs a fresh second
    factor, in plain words. Empty when it does not. ``before`` is ``None``
    for a new plan and ``after`` is ``None`` when the plan ends."""
    if not real_money or after is None:
        return ()
    if before is None:
        return ("a new plan puts real money in",)
    reasons: list[str] = []
    if after.portfolio_id != before.portfolio_id:
        reasons.append("the plan moves to another portfolio")
    if after.currency.upper() != before.currency.upper():
        reasons.append("the plan's currency changes")
    elif after.amount > before.amount:
        reasons.append("the amount goes up")
    if _PER_YEAR.get(after.cadence, 0) > _PER_YEAR.get(before.cadence, 0):
        reasons.append("the plan buys more often")
    if not _same_target(before.target, after.target):
        reasons.append("the mix changes")
    if after.acts == "auto" and after.active:
        if before.acts != "auto":
            reasons.append("the plan moves to Automatic")
        elif not before.active:
            reasons.append("the plan resumes on Automatic")
    return tuple(reasons)


def require_plan_change(
    principal: Principal,
    before: PlanSnapshot | None,
    after: PlanSnapshot | None,
    *,
    real_money: bool,
) -> tuple[str, ...]:
    """Raise ``StepUpRequired`` when the change needs a fresh second factor
    the principal has not given. Returns the reasons, for the audit row."""
    reasons = step_up_reasons(before, after, real_money=real_money)
    if reasons:
        require(principal, Permission.PLAN_RAISE)
    return reasons
