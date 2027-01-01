"""Calendar rhythms: on which sessions a strategy decides.

A weekly, monthly, quarterly or yearly rhythm decides on the last session of
its period, so the orders fill at the open of the next one ("the first
trading day of the quarter"). The answer comes from the exchange calendar,
which is published in advance, so it never needs the next bar
(:mod:`stonks.features.sessions`). Every day counts for ``daily``, also a
Sunday, because coins trade then.

A book may have no run on that session: its own exchange is closed that day,
or the run failed. When the caller knows the last day the book decided, the
period is made up on the next day it does (:func:`is_due`), once.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from datetime import date, timedelta
from functools import lru_cache
from typing import Literal, get_args

from stonks.features.sessions import is_session, last_session_of_month, weekly_session

__all__ = [
    "RHYTHMS",
    "Rhythm",
    "decision_days",
    "is_decision_day",
    "is_due",
    "is_month_end_due",
    "is_week_session_due",
    "last_month_end",
]

Rhythm = Literal["daily", "weekly", "monthly", "quarterly", "yearly"]
RHYTHMS: tuple[Rhythm, ...] = get_args(Rhythm)

_ONE_DAY = timedelta(days=1)
_MONTHS: Mapping[str, tuple[int, ...]] = {
    "monthly": tuple(range(1, 13)),
    "quarterly": (3, 6, 9, 12),
    "yearly": (12,),
}


def decision_days(day: date, rhythm: Rhythm) -> Iterator[date]:
    """The decision days on or before ``day``, newest first, without end."""
    if rhythm == "daily":
        return _sessions_back(day)
    if rhythm == "weekly":
        return _week_ends(day)
    if rhythm not in _MONTHS:
        raise ValueError(f"unknown rhythm {rhythm!r}; choose one of {list(RHYTHMS)}")
    return _month_ends(day, _MONTHS[rhythm])


def is_due(day: date, newest: date, last_decided: date | None = None) -> bool:
    """Whether to decide on ``day`` for the newest decision day on or before
    it: on that very day, or later when the book has not decided since
    (``last_decided`` is before it). Without ``last_decided`` only the day
    itself counts, so a book just started never trades mid-period."""
    return newest == day or (last_decided is not None and last_decided < newest <= day)


def is_decision_day(day: date, rhythm: Rhythm, last_decided: date | None = None) -> bool:
    """Whether the rhythm decides on ``day``, a missed day included."""
    return is_due(day, next(decision_days(day, rhythm)), last_decided)


def is_month_end_due(day: date, months: Collection[int], last_decided: date | None = None) -> bool:
    """Whether to decide on ``day`` for the last session of the newest month
    in ``months``."""
    if not months:
        return False
    return is_due(day, last_month_end(day, frozenset(months)), last_decided)


@lru_cache(maxsize=1024)
def last_month_end(day: date, months: frozenset[int]) -> date:
    """The newest last session of a month in ``months`` on or before ``day``."""
    if not months or not months <= set(range(1, 13)):
        raise ValueError(f"no rebalance month in {sorted(months)}")
    return next(_month_ends(day, months))


def is_week_session_due(day: date, weekday: int, last_decided: date | None = None) -> bool:
    """Whether to decide on ``day`` for the week's session on ``weekday``
    (:func:`~stonks.features.sessions.weekly_session`)."""
    week = day
    while (session := weekly_session(week, weekday)) is None or session > day:
        week -= timedelta(days=7)
    return is_due(day, session, last_decided)


def _sessions_back(day: date) -> Iterator[date]:
    yield day
    while True:
        day -= _ONE_DAY
        if is_session(day):
            yield day


def _week_ends(day: date) -> Iterator[date]:
    monday = day - timedelta(days=day.weekday())
    while True:
        last = next(
            (d for n in range(4, -1, -1) if is_session(d := monday + timedelta(days=n))), None
        )
        if last is not None and last <= day:
            yield last
        monday -= timedelta(days=7)


def _month_ends(day: date, months: Collection[int]) -> Iterator[date]:
    year, month = day.year, day.month
    while True:
        if month in months:
            last = last_session_of_month(year, month)
            if last <= day:
                yield last
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
