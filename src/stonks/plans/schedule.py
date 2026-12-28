"""When a plan is due (REQ-LEAD-PLAN-4).

A plan has a first date and a cadence. Its due dates are the first date,
then one step after it, two steps after it, and so on:

- ``weekly``: seven days a step.
- ``monthly`` and ``quarterly``: one or three months a step, always on the
  day of the month of the first date. A month without that day (the 31st in
  April, the 30th in February) uses its last day, and the next month goes
  back to the first date's day.

A due date that falls on a day an exchange is closed moves to the next day
that exchange is open (:func:`open_day`). Each ticker uses its own
exchange's calendar, so one due date can be a Friday in London and the
Monday after in New York.

Everything here is pure: no state, no lake, no clock.
"""

from __future__ import annotations

import calendar as _calendar
from datetime import date, timedelta
from typing import Literal, get_args

from stonks.scheduling.calendar import CalendarRangeError, MarketCalendar

__all__ = [
    "CADENCES",
    "Cadence",
    "due_date",
    "due_dates",
    "next_due",
    "open_day",
    "trading_days_after",
]

Cadence = Literal["weekly", "monthly", "quarterly"]
CADENCES: tuple[str, ...] = get_args(Cadence)

#: A bound on every walk over due dates, so a far window can never stall.
_MAX_STEPS = 10_000


def _months(cadence: str) -> int:
    if cadence == "monthly":
        return 1
    if cadence == "quarterly":
        return 3
    raise ValueError(f"unknown cadence {cadence!r}; use one of {', '.join(CADENCES)}")


def due_date(first: date, cadence: Cadence, step: int) -> date:
    """The ``step``-th due date of a plan that starts on ``first`` (step 0 is
    ``first``)."""
    if step < 0:
        raise ValueError("a step is never negative")
    if cadence == "weekly":
        return first + timedelta(days=7 * step)
    total = first.month - 1 + _months(cadence) * step
    year, month = first.year + total // 12, total % 12 + 1
    last = _calendar.monthrange(year, month)[1]
    return date(year, month, min(first.day, last))


def due_dates(first: date, cadence: Cadence, start: date, end: date) -> list[date]:
    """Every due date with ``start <= day <= end``, in order."""
    if cadence not in CADENCES:
        raise ValueError(f"unknown cadence {cadence!r}; use one of {', '.join(CADENCES)}")
    out: list[date] = []
    for step in range(_MAX_STEPS):
        day = due_date(first, cadence, step)
        if day > end:
            break
        if day >= start:
            out.append(day)
    return out


def next_due(first: date, cadence: Cadence, on_or_after: date) -> date:
    """The first due date on or after ``on_or_after``."""
    if cadence not in CADENCES:
        raise ValueError(f"unknown cadence {cadence!r}; use one of {', '.join(CADENCES)}")
    for step in range(_MAX_STEPS):
        day = due_date(first, cadence, step)
        if day >= on_or_after:
            return day
    raise ValueError(f"no due date within {_MAX_STEPS} steps of {first}")


def open_day(day: date, calendar: MarketCalendar) -> date:
    """``day`` when the exchange trades on it, else its next open day. A day
    past the calendar's range (about a year ahead for most exchanges) stays
    as it is until its holidays are known."""
    try:
        if calendar.is_trading_day(day):
            return day
        return calendar.next_session(day).date
    except CalendarRangeError:
        return day


def trading_days_after(calendar: MarketCalendar, day: date, until: date) -> int:
    """How many sessions lie after ``day`` up to and including ``until``."""
    if until <= day:
        return 0
    return len(calendar.sessions(day + timedelta(days=1), until))
