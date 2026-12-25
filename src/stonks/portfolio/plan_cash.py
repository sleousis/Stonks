"""A plan's money on a broker portfolio (REQ-LEAD-CASH-3, REQ-LEAD-CASH-4).

On a broker portfolio the person's own standing order brings the money
(REQ-LEAD-CASH-1). Stonks never moves money and never borrows for a plan:

- **Settled free cash only (CASH-3, P26).** A date spends the plan's amount
  plus its own carry-over, and never more than the settled free cash the
  broker reports. Other money in the account is never the plan's, and a
  plan never sells to pay for a date (it only buys,
  :mod:`stonks.portfolio.contributions`). Cash the broker cannot report
  counts as none.
- **Short cash (CASH-4).** The person is warned three business days before
  a date the money is not there yet (the same lead as the standing order).
  A short date is checked again on each of the 5 trading days after it,
  then marked missed. The person then picks skip, invest what arrived or
  wait, and skip is the default: nothing is bought without a tap.

Everything here is pure: the plan run asks these rules and does the rest.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Literal

from stonks.portfolio.contributions import STANDING_ORDER_LEAD_DAYS, standing_order_day

__all__ = [
    "DEFAULT_MISSED_CHOICE",
    "RETRY_TRADING_DAYS",
    "SHORT_CASH_WARNING_DAYS",
    "MissedChoice",
    "PlanSpend",
    "ShortCashStep",
    "plan_spend",
    "short_cash_step",
    "short_cash_warning_day",
]

#: Business days before a date the person is told the money is short.
SHORT_CASH_WARNING_DAYS = STANDING_ORDER_LEAD_DAYS
#: Trading days after a short date that are checked again before it is missed.
RETRY_TRADING_DAYS = 5

#: ``buy``: the money is there. ``retry``: check again on the next trading
#: day. ``missed``: the retries are over, ask the person.
ShortCashStep = Literal["buy", "retry", "missed"]
#: What the person picks for a missed date.
MissedChoice = Literal["skip", "invest_what_arrived", "wait"]
DEFAULT_MISSED_CHOICE: MissedChoice = "skip"


@dataclass(frozen=True)
class PlanSpend:
    #: What the date may spend.
    money: float
    #: What is missing of the amount plus the carry-over (0 when nothing).
    short_by: float

    @property
    def short(self) -> bool:
        return self.short_by > 0.005


def _amount(name: str, value: float) -> float:
    if not (math.isfinite(value) and value >= 0):
        raise ValueError(f"{name} must be zero or more, got {value!r}")
    return float(value)


def plan_spend(amount: float, *, carry: float, settled_free_cash: float | None) -> PlanSpend:
    """What a date of ``amount`` plus ``carry`` may spend when the broker
    reports ``settled_free_cash`` (``None`` when it cannot)."""
    wanted = _amount("amount", amount) + _amount("carry", carry)
    cash = settled_free_cash
    room = max(float(cash), 0.0) if cash is not None and math.isfinite(cash) else 0.0
    money = min(wanted, room)
    return PlanSpend(money=money, short_by=wanted - money)


def short_cash_warning_day(due: date) -> date:
    """The day the person is warned that the money for ``due`` is short."""
    return standing_order_day(due, SHORT_CASH_WARNING_DAYS)


def short_cash_step(*, cash_ok: bool, trading_days_after: int) -> ShortCashStep:
    """What a date does ``trading_days_after`` sessions after it (0 on the
    date itself) when the money is there (``cash_ok``) or not."""
    if trading_days_after < 0:
        raise ValueError(f"trading_days_after must be zero or more, got {trading_days_after}")
    if trading_days_after > RETRY_TRADING_DAYS:
        return "missed"
    if cash_ok:
        return "buy"
    return "missed" if trading_days_after == RETRY_TRADING_DAYS else "retry"
