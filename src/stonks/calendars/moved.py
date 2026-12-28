"""Earnings reports whose date moved (REQ-NOTIF-EVENT-5).

The earnings calendar keeps one row per ``(ticker, period_end)`` and every
earlier date of it in ``earnings_calendar_versions``. So a report on 3
November that Stonks once listed on 29 October is known to be the same
report. :func:`moved_reports` finds those, and :meth:`MovedReport.last_told`
says which of its dates a person heard about last. The event alerts
(:mod:`stonks.calendars.alerts`) and the event rules of the price alert
editor (:mod:`stonks.price_alerts.events`) send one update from it, in the
same words.

Dividends have no such link: their calendar rows are keyed by the
ex-dividend date itself, so a new date is a new event.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from stonks.calendars.alert_kinds.base import when
from stonks.calendars.alert_kinds.earnings_upcoming import report_words
from stonks.calendars.store import CalendarStore

#: The alert kind a moved report belongs to.
EARNINGS_KIND = "earnings_upcoming"


@dataclass(frozen=True)
class MovedReport:
    ticker: str
    name: str | None
    period_end: date
    #: The date it has now.
    report_date: date
    before_after_market: str | None
    #: Every other date it had before.
    earlier: frozenset[date]

    def last_told(self, told: Sequence[date]) -> date | None:
        """The last of ``told`` (oldest first) that is a date of this report,
        or ``None`` when the person never heard about it."""
        for day in reversed(told):
            if day == self.report_date or day in self.earlier:
                return day
        return None

    def title(self, zone: str) -> str:
        return f"{self.ticker}: earnings moved to {self._words(zone)[0].isoformat()}"

    def body(self, old: date, today: date, zone: str) -> str:
        """The new day and the ``old`` one, both in the person's ``zone``
        (REQ-NOTIF-EVENT-4)."""
        day, timing = self._words(zone)
        text = f"{self.name or self.ticker} now reports {when(day, today)}"
        text += f", {timing}," if timing else ","
        was = old + (day - self.report_date)
        return f"{text} not on {was.isoformat()}."

    def _words(self, zone: str) -> tuple[date, str]:
        return report_words(self.ticker, self.report_date, self.before_after_market, zone)


def moved_reports(
    store: CalendarStore, today: date, tickers: Sequence[str] | None = None
) -> dict[str, list[MovedReport]]:
    """Reports on ``today`` or later that once had another date, by ticker."""
    out: dict[str, list[MovedReport]] = {}
    for row in store.moved_earnings(today, tickers=tickers):
        out.setdefault(row["ticker"], []).append(
            MovedReport(
                ticker=row["ticker"],
                name=row["name"],
                period_end=row["period_end"],
                report_date=row["report_date"],
                before_after_market=row["before_after_market"],
                earlier=frozenset(row["earlier"]),
            )
        )
    return out
