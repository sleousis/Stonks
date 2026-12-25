"""Alert before a company reports earnings.

For a person, the day and the market's open or close are said in their own
time zone, with the normalized ``before_after_market`` value
(REQ-NOTIF-EVENT-4): a US report after the close is the next morning in
Tokyo. The dedupe key keeps the exchange's report date, so it never moves.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta

from stonks.calendars.alert_kinds.base import AlertAudience, EventAlertKind, EventHit, when
from stonks.calendars.store import CalendarStore
from stonks.core.zones import clock_text, in_zone
from stonks.logging import get_logger

_log = get_logger("stonks.calendars.alert_kinds.earnings")

_TIMING = {"before": "before the open", "after": "after the close", "during": "during the session"}
#: The edge of the session a report is timed against, and how it reads.
_EDGE = {"before": ("open", "the market opens at"), "after": ("close", "the market closes at")}


def session_edge(ticker: str, day: date, timing: str | None) -> datetime | None:
    """The UTC open (``before``) or close (``after``) of the ticker's market
    on ``day``, or ``None`` when the timing or the calendar is unknown."""
    from stonks.scheduling.calendar import calendar_for_ticker

    edge = _EDGE.get(timing or "")
    if edge is None:
        return None
    try:
        session = calendar_for_ticker(ticker).session(day)
    except Exception as exc:  # an unknown exchange or a day outside the calendar
        _log.debug("earnings.no_session", ticker=ticker, error=str(exc))
        return None
    if session is None:
        return None
    return session.open if edge[0] == "open" else session.close


class EarningsUpcoming(EventAlertKind):
    kind = "earnings_upcoming"
    label = "Earnings coming up"
    topic = "earnings"
    default_days_ahead = 2

    def hits(
        self, store: CalendarStore, tickers: Sequence[str], today: date, days_ahead: int
    ) -> list[EventHit]:
        return self._hits(store, tickers, today, days_ahead, None)

    def hits_for(
        self, store: CalendarStore, audience: AlertAudience, today: date, days_ahead: int
    ) -> list[EventHit]:
        if not audience.tickers:
            return []
        return self._hits(store, audience.tickers, today, days_ahead, audience.time_zone)

    def _hits(
        self,
        store: CalendarStore,
        tickers: Sequence[str],
        today: date,
        days_ahead: int,
        zone: str | None,
    ) -> list[EventHit]:
        out = []
        for e in store.earnings(today, today + timedelta(days=days_ahead), tickers=tickers):
            timing = _TIMING.get(e.before_after_market or "")
            day = e.report_date
            clock = None
            if zone is not None:
                edge = session_edge(e.ticker, e.report_date, e.before_after_market)
                if edge is not None:
                    day = in_zone(edge, zone).date()
                    clock = f"{_EDGE[str(e.before_after_market)][1]} {clock_text(edge, zone)}"
            body = f"{e.name or e.ticker} reports {when(day, today)}"
            if timing and clock:
                body += f", {timing} ({clock})."
            else:
                body += f", {timing}." if timing else "."
            out.append(
                EventHit(
                    kind=self.kind,
                    ticker=e.ticker,
                    event_date=e.report_date,
                    title=f"{e.ticker}: earnings {when(day, today)}",
                    body=body,
                )
            )
        return out
