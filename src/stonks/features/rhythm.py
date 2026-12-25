"""Calendar rhythms: on which sessions a strategy decides.

A weekly, monthly, quarterly or yearly rhythm decides on the last session of
its period, so the orders fill at the open of the next one ("the first
trading day of the quarter"). The answer comes from the exchange calendar,
which is published in advance, so it never needs the next bar
(:mod:`stonks.features.sessions`). Every day counts for ``daily``, also a
Sunday, because coins trade then.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import date, timedelta
from typing import Literal, get_args

from stonks.features.sessions import is_session, last_session_of_month

__all__ = ["RHYTHMS", "Rhythm", "decision_days", "is_decision_day"]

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


def is_decision_day(day: date, rhythm: Rhythm) -> bool:
    """Whether the rhythm decides on ``day``."""
    return next(decision_days(day, rhythm)) == day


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


def _month_ends(day: date, months: tuple[int, ...]) -> Iterator[date]:
    year, month = day.year, day.month
    while True:
        if month in months:
            last = last_session_of_month(year, month)
            if last <= day:
                yield last
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
