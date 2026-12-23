"""When a held contract rolls, and onto which contract (REQ-LEAD-FUT-4).

A contract is due on a day when that day leaves ``roll_sessions`` sessions
or fewer before its deadline (the earlier of first notice day and last
trade day), so a roll happens at least that many sessions before it. The
contract it rolls onto is the next one of the same root that is priceable,
not due itself and has a price that day. With none, the position closes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import date, timedelta

from stonks.core.futures import FuturesContract
from stonks.logging import get_logger

__all__ = [
    "SessionsLeft",
    "calendar_sessions",
    "is_due",
    "next_contract",
    "weekday_sessions",
]

_log = get_logger("stonks.futures.roll")

#: Sessions after ``as_of`` up to and including ``deadline``.
SessionsLeft = Callable[[date, date], int]


def weekday_sessions(as_of: date, deadline: date) -> int:
    """Weekdays after ``as_of`` up to ``deadline`` (a calendar-free count)."""
    days = 0
    d = as_of + timedelta(days=1)
    while d <= deadline:
        days += d.weekday() < 5
        d += timedelta(days=1)
    return days


def calendar_sessions(code: str) -> SessionsLeft:
    """Sessions on an exchange calendar, the weekday count when the
    calendar does not know the code or the dates."""

    def count(as_of: date, deadline: date) -> int:
        if deadline <= as_of:
            return 0
        try:
            from stonks.scheduling.calendar import get_calendar

            return len(get_calendar(code).sessions(as_of + timedelta(days=1), deadline))
        except Exception as exc:
            _log.warning("futures.roll.calendar_fallback", code=code, error=str(exc))
            return weekday_sessions(as_of, deadline)

    return count


def is_due(
    contract: FuturesContract,
    as_of: date,
    roll_sessions: int,
    sessions_left: SessionsLeft = weekday_sessions,
) -> bool:
    """Whether a holder of ``contract`` must be out of it on ``as_of``. A
    contract that cannot be priced is always due: it cannot be held."""
    if not contract.priceable:
        return True
    if as_of >= contract.deadline:
        return True
    return sessions_left(as_of, contract.deadline) <= roll_sessions


def next_contract(
    contracts: Iterable[FuturesContract],
    root: str,
    as_of: date,
    roll_sessions: int,
    prices: Mapping[str, float],
    *,
    sessions_left: SessionsLeft = weekday_sessions,
    after: date | None = None,
) -> FuturesContract | None:
    """The earliest contract of ``root`` that may be held on ``as_of``:
    priceable, not due, with a price that day, and when ``after`` is given
    with a deadline after it."""
    best: FuturesContract | None = None
    for c in contracts:
        if c.root != root or not c.priceable:
            continue
        price = prices.get(c.symbol)
        if price is None or price != price or price <= 0:
            continue
        if after is not None and c.deadline <= after:
            continue
        if is_due(c, as_of, roll_sessions, sessions_left):
            continue
        if best is None or (c.deadline, c.symbol) < (best.deadline, best.symbol):
            best = c
    return best
