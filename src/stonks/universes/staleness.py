"""When a stored universe's members are out of date (REQ-UNIV-SET-26).

The ``universes_refresh`` job runs after every NYSE close, so a universe
whose last refresh is older than two session closes has missed at least
one scheduled refresh. A universe whose last refresh did not finish is out
of date too, even when the members of the last good refresh are recent.
A universe that never refreshed has no members at all: that is its own
state ("not filled yet"), not a stale one.

The calendar is a parameter so this module stays free of the scheduler.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from stonks.scheduling.calendar import MarketCalendar

#: Session closes after the last refresh that make a universe stale.
STALE_AFTER_SESSIONS = 2
#: Past this many days, at least two sessions have closed on any calendar
#: we know, so the calendar is not read.
_SURELY_STALE_DAYS = 14


@dataclass(frozen=True)
class Staleness:
    stale: bool
    #: Why, in plain words; ``None`` when not stale.
    reason: str | None = None


FRESH = Staleness(False)


def as_utc(when: datetime) -> datetime:
    """Aware UTC; a naive time is read as UTC, like every stored one."""
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def closes_between(calendar: MarketCalendar | None, since: datetime, until: datetime) -> int:
    """Session closes in ``(since, until]``. Without a calendar, or outside
    its range, weekdays after 21:00 UTC stand in for NYSE closes."""
    since, until = as_utc(since), as_utc(until)
    if until <= since:
        return 0
    if calendar is not None:
        try:
            sessions = calendar.sessions(since.date(), until.date())
        except (KeyError, ValueError):  # an unknown calendar or a range error
            sessions = None
        if sessions is not None:
            return sum(1 for s in sessions if since < as_utc(s.close) <= until)
    count, day = 0, since.date()
    while day <= until.date():
        close = datetime(day.year, day.month, day.day, 21, tzinfo=UTC)
        if day.weekday() < 5 and since < close <= until:
            count += 1
        day += timedelta(days=1)
    return count


def universe_staleness(
    refreshed_at: datetime | None,
    failed_at: datetime | None,
    now: datetime,
    calendar: MarketCalendar | Callable[[], MarketCalendar | None] | None = None,
) -> Staleness:
    """Whether the members of a universe refreshed at ``refreshed_at`` are
    out of date at ``now``. ``failed_at``: the last refresh did not finish.
    ``calendar`` may be a function that builds it: it is called only when a
    recent refresh needs the sessions counted."""
    if failed_at is not None:
        return Staleness(True, "The last refresh did not finish.")
    if refreshed_at is None:
        return FRESH
    now = as_utc(now)
    refreshed = as_utc(refreshed_at)
    if now - refreshed > timedelta(days=_SURELY_STALE_DAYS):
        closes = STALE_AFTER_SESSIONS
    else:
        cal = calendar() if callable(calendar) else calendar
        closes = closes_between(cal, refreshed, now)
    if closes >= STALE_AFTER_SESSIONS:
        return Staleness(True, "Not refreshed for two market days or more.")
    return FRESH
