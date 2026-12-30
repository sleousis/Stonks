"""Deciding only once a day, a week or a month (REQ-FLOW-BLOCK-6).

A rhythm holds back new decisions, the buys and the sells of the rules, until
the last trading day of the week or month on the exchange of each name. A
Friday the exchange is closed moves the week's day to Thursday. Stops are not
decisions and act on every bar.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from functools import lru_cache
from typing import Literal, get_args

from stonks.core.interval import Interval
from stonks.scheduling.calendar import (
    CalendarRangeError,
    MarketCalendar,
    UnknownCalendarError,
    calendar_for_ticker,
)

__all__ = ["RHYTHMS", "Rhythm", "decides_on"]

Rhythm = Literal["day", "week", "month"]
RHYTHMS: tuple[Rhythm, ...] = get_args(Rhythm)


def decides_on(
    every: Rhythm | None,
    ticker: str,
    asset_class: str | None,
    at: datetime,
    interval: Interval,
) -> bool:
    """Whether a decision on the bar ``at`` is one of the rhythm. A market
    with no known calendar, or a day outside it, decides: a gap in a calendar
    never stops a strategy without a word."""
    if every is None or (every == "day" and not interval.is_intraday):
        return True
    try:
        calendar = calendar_for_ticker(ticker, asset_class)
        if every != "day" and not _last_of(calendar, at.date(), every):
            return False
        if not interval.is_intraday:
            return True
        session = calendar.session(at.date())
        ends = at.replace(tzinfo=UTC) + interval.to_timedelta()
        return session is None or ends >= session.close
    except (UnknownCalendarError, CalendarRangeError):
        return True


@lru_cache(maxsize=16384)
def _last_of(calendar: MarketCalendar, day: date, every: str) -> bool:
    after = calendar.next_session(day).date
    if every == "month":
        return (after.year, after.month) != (day.year, day.month)
    return after.isocalendar()[:2] != day.isocalendar()[:2]
