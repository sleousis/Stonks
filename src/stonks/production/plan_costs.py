"""A plan's planned and real cost, date by date (REQ-LEAD-COST-4).

Before a date the plan estimates its cost
(:func:`stonks.production.plan_checks.estimate_plan_cost`). After the fills
:func:`review_plan_costs` puts that estimate beside what the date really
cost: the commissions booked in the plan's ledger
(:class:`stonks.portfolio.contributions.PlanLedger`) plus what its
conversions cost. The plan page shows each date and the total cost so far
as a share of all money put in (P22: costs are measured, not assumed).

Pure over what it is given: no lake, no state, no broker. Money is in the
plan's currency and rounded to the cent.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from stonks.portfolio.contributions import PlanLedger, cents

__all__ = ["DateCost", "PlanCostReview", "review_plan_costs"]

_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class DateCost:
    """One due date: what it was planned to cost and what it cost."""

    due: date
    #: The estimate before the date, ``None`` when none was kept.
    planned: Decimal | None
    #: Commissions and conversions after the fills, ``None`` until filled.
    actual: Decimal | None
    #: The money put in on this date (0 until filled).
    deposited: Decimal = _ZERO

    @property
    def difference(self) -> Decimal | None:
        """Real minus planned: above 0 means it cost more than planned."""
        if self.planned is None or self.actual is None:
            return None
        return self.actual - self.planned


@dataclass(frozen=True)
class PlanCostReview:
    dates: tuple[DateCost, ...]
    #: All money put in so far.
    deposited: Decimal
    #: All real cost so far.
    cost: Decimal
    #: Every planned cost, filled dates or not.
    planned: Decimal
    #: The planned cost of the filled dates only, to compare with ``cost``.
    planned_filled: Decimal

    @property
    def share(self) -> float:
        """The total cost so far as a share of all money put in."""
        return float(self.cost / self.deposited) if self.deposited > 0 else 0.0


def review_plan_costs(
    *,
    planned: Mapping[date, float],
    ledger: PlanLedger,
    conversions: Mapping[date, float] | None = None,
) -> PlanCostReview:
    """Each date's planned and real cost. ``planned`` holds the estimate
    of each date (``PlanCostEstimate.total``), ``ledger`` the fills and
    ``conversions`` what each date's conversions really cost."""
    conv = conversions or {}
    filled = {entry.due: entry for entry in ledger.entries}
    rows: list[DateCost] = []
    for due in sorted(set(planned) | set(filled)):
        plan = cents(planned[due]) if due in planned else None
        entry = filled.get(due)
        if entry is None:
            rows.append(DateCost(due=due, planned=plan, actual=None))
            continue
        actual = entry.fees + cents(conv.get(due, 0.0))
        rows.append(DateCost(due=due, planned=plan, actual=actual, deposited=entry.deposited))
    done = [r for r in rows if r.actual is not None]
    return PlanCostReview(
        dates=tuple(rows),
        deposited=sum((r.deposited for r in done), _ZERO),
        cost=sum((r.actual for r in done if r.actual is not None), _ZERO),
        planned=sum((r.planned for r in rows if r.planned is not None), _ZERO),
        planned_filled=sum((r.planned for r in done if r.planned is not None), _ZERO),
    )
