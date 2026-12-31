"""How current a daily series is on its own exchange, and the close its day
change runs from. The chart page and the bars of a watchlist quote share it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from stonks.scheduling.calendar import (
    CalendarRangeError,
    UnknownCalendarError,
    calendar_for_ticker,
    last_closed_session,
)


@dataclass(frozen=True)
class ChartFreshness:
    """How current a daily chart is on the ticker's own exchange."""

    #: The latest session that has closed; None without a known calendar.
    last_session: date | None
    #: The newest bar is older than ``last_session``.
    stale: bool
    #: While the newest bar's session is open: the previous session's close.
    day_change_since: datetime | None


def chart_freshness(
    ticker: str,
    asset_class: str | None,
    last_bar: date | None,
    now: datetime,
    *,
    delisted: bool = False,
) -> ChartFreshness:
    """The last closed session of ``ticker``'s exchange at ``now``, whether
    a daily series ending on ``last_bar`` is older than it (REQ-UNIV-MKT-8),
    and, when the newest bar's session has not closed yet, the previous
    close its day change runs from (REQ-UX-DATA-4). A delisted name is never
    stale: no new bars will come."""
    closed = last_closed_session(ticker, asset_class, now)
    if closed is None or last_bar is None:
        return ChartFreshness(last_session=closed, stale=False, day_change_since=None)
    since: datetime | None = None
    if last_bar > closed:
        try:
            since = calendar_for_ticker(ticker, asset_class).previous_session(last_bar).close
        except (UnknownCalendarError, CalendarRangeError):
            since = None
    return ChartFreshness(
        last_session=closed,
        stale=not delisted and last_bar < closed,
        day_change_since=since,
    )
