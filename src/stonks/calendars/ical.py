"""The calendar as an iCalendar feed (RFC 5545, REQ-UNIV-CAL-17).

Earnings and ex-dividend dates become all-day events (``VALUE=DATE``), so a
date never moves a day when a calendar app shows it in another time zone.
The feed names tickers and the event only: never a quantity, a position or
an amount held, because a subscribed URL can end up in places the person
did not plan for.

Each event's ``UID`` is built from the ticker and what the event is about
(the fiscal period for earnings, the ex-date for dividends), so a moved
report date updates the event in the subscriber's calendar instead of
adding a second one.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from stonks.calendars.models import DividendEvent, EarningsEvent

#: Longest content line in octets before it is folded (RFC 5545 3.1).
_FOLD_AT = 75
_PRODID = "-//Stonks//Calendar feed//EN"
_TIMING = {"before": "before the open", "during": "during the session", "after": "after the close"}


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> list[str]:
    """``line`` split into pieces of at most 75 octets, never inside a
    UTF-8 character; every piece after the first starts with a space."""
    out: list[str] = []
    current = ""
    size = 0
    limit = _FOLD_AT
    for ch in line:
        width = len(ch.encode("utf-8"))
        if size + width > limit:
            out.append(current)
            current, size, limit = " ", 1, _FOLD_AT
        current += ch
        size += width
    out.append(current)
    return out


def _day(d: date) -> str:
    return d.strftime("%Y%m%d")


def _stamp(at: datetime) -> str:
    return at.strftime("%Y%m%dT%H%M%SZ")


def _uid(kind: str, ticker: str, key: date) -> str:
    safe = "".join(c if c.isalnum() or c in "-." else "-" for c in ticker.lower())
    return f"{kind}-{safe}-{_day(key)}@stonks"


@dataclass(frozen=True)
class CalendarItem:
    """One all-day event. ``key`` is stable from read to read (the ``UID``
    of the feed, and the identity of a pushed copy)."""

    key: str
    day: date
    summary: str
    description: str


def earnings_item(e: EarningsEvent) -> CalendarItem:
    timing = _TIMING.get(e.before_after_market or "", "time not given")
    who = f"{e.name} ({e.ticker})" if e.name else e.ticker
    return CalendarItem(
        key=_uid("earnings", e.ticker, e.period_end),
        day=e.report_date,
        summary=f"{e.ticker} earnings",
        description=f"{who} reports for the period ending {e.period_end.isoformat()}, {timing}.",
    )


def dividend_item(d: DividendEvent) -> CalendarItem:
    who = f"{d.name} ({d.ticker})" if d.name else d.ticker
    description = f"{who} goes ex-dividend."
    if d.pay_date is not None:
        description += f" Paid on {d.pay_date.isoformat()}."
    return CalendarItem(
        key=_uid("exdiv", d.ticker, d.ex_date),
        day=d.ex_date,
        summary=f"{d.ticker} ex-dividend",
        description=description,
    )


def calendar_items(
    earnings: Iterable[EarningsEvent], dividends: Iterable[DividendEvent]
) -> list[CalendarItem]:
    """Earnings first, then ex-dividend dates, in the order given."""
    return [earnings_item(e) for e in earnings] + [dividend_item(d) for d in dividends]


def _event(item: CalendarItem, stamp: str) -> list[str]:
    return [
        "BEGIN:VEVENT",
        f"UID:{item.key}",
        f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{_day(item.day)}",
        f"DTEND;VALUE=DATE:{_day(item.day + timedelta(days=1))}",
        f"SUMMARY:{_escape(item.summary)}",
        f"DESCRIPTION:{_escape(item.description)}",
        "TRANSP:TRANSPARENT",
        "END:VEVENT",
    ]


def feed_text(
    earnings: Sequence[EarningsEvent],
    dividends: Sequence[DividendEvent],
    *,
    now: datetime,
    name: str,
) -> str:
    """The whole ``VCALENDAR`` with CRLF line ends."""
    stamp = _stamp(now)
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{_PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape(name)}",
        # A hint to clients that poll; Google keeps its own schedule.
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
        "X-PUBLISHED-TTL:PT6H",
    ]
    for item in calendar_items(earnings, dividends):
        lines += _event(item, stamp)
    lines.append("END:VCALENDAR")
    return "".join(piece + "\r\n" for line in lines for piece in _fold(line))
