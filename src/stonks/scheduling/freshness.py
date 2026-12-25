"""How current a price series is, in missed sessions (REQ-DATA-FRESH-4).

One rule for ``stonks health``, the Data page and its API: count the
sessions of the ticker's own exchange that Stonks should hold by now and
does not. A holiday is no session, so a long closure never flags fresh
data, and a weekday that never arrived counts at once.

A session counts as missed once

- it closed more than :data:`GRACE` ago, so the update after the next close
  has had its turn and one late answer heals itself, and
- an update ran after it. The daily update follows US sessions
  (``scheduling.config``), so a London session on a US holiday, or a crypto
  day on a weekend, is not late before that update.

An exchange no calendar knows falls back to calendar days
(:data:`CALENDAR_DAYS`).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import cached_property
from typing import Literal

from stonks.scheduling.calendar import (
    US_CALENDAR,
    CalendarRangeError,
    UnknownCalendarError,
    calendar_for_exchange,
    ensure_utc,
    get_calendar,
)

__all__ = [
    "CALENDAR_DAYS",
    "SESSION_LIMITS",
    "Freshness",
    "SessionFreshness",
    "exchange_code",
]

#: How current a series is.
Freshness = Literal["fresh", "stale", "old"]

#: Missed sessions a series may have and still be fresh, then stale. A
#: weekly price stands for the week after it.
SESSION_LIMITS: dict[str | None, tuple[int, int]] = {"1w": (7, 15), None: (0, 5)}
#: The same in calendar days, for an exchange no calendar knows.
CALENDAR_DAYS: dict[str | None, tuple[int, int]] = {"1w": (10, 21), None: (4, 10)}

#: A session is not missed until this long after its close: a day, plus time
#: for the next session's update.
GRACE = timedelta(hours=26)
#: The daily update is done this long after the US close it follows.
UPDATE_LAG = timedelta(hours=2)
#: How far back sessions are read. It holds far more than the largest limit.
_WINDOW_DAYS = 120


def exchange_code(ticker: str) -> str:
    """``AAPL.US`` to ``US``; empty without a suffix."""
    return ticker.rsplit(".", 1)[1].upper() if "." in ticker else ""


class SessionFreshness:
    """The rule at one moment. It keeps each exchange's sessions, so a list
    of many series reads every calendar once."""

    def __init__(self, now: datetime) -> None:
        self.now = ensure_utc(now)
        self._sessions: dict[str, list[date] | None] = {}

    @cached_property
    def due_by(self) -> datetime:
        """Sessions that closed up to this moment should be stored."""
        latest, day = self.now - GRACE, self.now.date()
        sessions = get_calendar(US_CALENDAR).sessions(
            day - timedelta(days=30), day + timedelta(days=1)
        )
        for session in reversed(sessions):
            if session.close <= self.now - UPDATE_LAG:
                return min(latest, session.close)
        return latest

    def due_sessions(self, code: str) -> list[date] | None:
        """The session days of exchange ``code`` that should be stored,
        newest first. ``None``: no calendar answers for it."""
        if code not in self._sessions:
            end = self.due_by.date() + timedelta(days=1)
            try:
                found = calendar_for_exchange(code).sessions(
                    end - timedelta(days=_WINDOW_DAYS), end
                )
            except (UnknownCalendarError, CalendarRangeError):
                found = []
            days = [s.date for s in reversed(found) if s.close <= self.due_by]
            self._sessions[code] = days or None
        return self._sessions[code]

    def missed(self, ticker: str, last: date) -> int | None:
        """How many sessions after ``last`` should be stored and are not, up
        to the window's length. ``None``: no calendar knows the exchange."""
        sessions = self.due_sessions(exchange_code(ticker))
        return None if sessions is None else sum(1 for day in sessions if day > last)

    def cutoffs(self, code: str, interval: str) -> tuple[date, date]:
        """``(fresh_from, stale_from)`` for an exchange code: a series whose
        last day is on or after the first is fresh, on or after the second
        stale, and before both old. What a whole-store query filters on."""
        sessions = self.due_sessions(code)
        if sessions is None:
            fresh, stale = CALENDAR_DAYS.get(interval, CALENDAR_DAYS[None])
            today = self.now.date()
            return today - timedelta(days=fresh), today - timedelta(days=stale)
        fresh, stale = SESSION_LIMITS.get(interval, SESSION_LIMITS[None])
        # at most n missed: the last day reaches the (n + 1)th newest session
        end = len(sessions) - 1
        return sessions[min(fresh, end)], sessions[min(stale, end)]

    def label(self, ticker: str, interval: str, last: date) -> Freshness:
        """The label of one series whose last bar is on ``last``."""
        fresh_from, stale_from = self.cutoffs(exchange_code(ticker), interval)
        if last >= fresh_from:
            return "fresh"
        return "stale" if last >= stale_from else "old"
