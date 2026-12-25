"""Trading moments of a suggested order (CHAT-MKT-1, 3, 6, 8, 9).

Pure answers from a :class:`~stonks.scheduling.calendar.MarketCalendar`,
so the assistant chat and the order drafts read one source:

- when an order drafted now can first execute (the next open, in the
  exchange's time and the person's time) and that drafts trade in regular
  hours only (live adapters refuse ``outside_rth``);
- the session phase now: the first and last :data:`PHASE_MINUTES` of a
  session are the ``opening_auction`` and the ``close``;
- whether a session close passed between two moments (a draft older than
  the last close needs a price recheck);
- whether the session an order was sent for is over (an order left from
  it would fill late);
- when a live book's submit window opens next;
- one plain line about the market today for the chat's turn context:
  open, closed, an exchange holiday or a half day, and the next session.

Nothing here reads a store. A calendar that does not know a day
(:class:`CalendarRangeError`) gives no answer rather than a guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from stonks.scheduling.calendar import (
    NO_OPENING,
    CalendarRangeError,
    MarketCalendar,
    Session,
    UnknownCalendarError,
    calendar_for_ticker,
    ensure_utc,
)

#: The opening auction and the close are this many minutes of a session.
PHASE_MINUTES = 15

SessionPhase = Literal["opening_auction", "close"]

#: How the turn context names a phase.
PHASE_WORDS: dict[str, str] = {"opening_auction": "opening auction", "close": "close"}


@dataclass(frozen=True)
class FirstExecution:
    """When a draft made outside the session can first execute."""

    opens_at: datetime
    #: ``YYYY-MM-DDTHH:MM`` in the exchange's own time zone.
    exchange_time: str
    #: ``HH:MM <zone>`` in the person's time zone, with the date first when
    #: it differs from the exchange's date.
    local_time: str
    #: Drafts trade in regular hours only.
    extended_hours: bool = False

    def as_card(self) -> dict[str, object]:
        return {
            "exchangeTime": self.exchange_time,
            "localTime": self.local_time,
            "extendedHours": self.extended_hours,
        }


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def ticker_calendar(ticker: str, asset_class: str | None = None) -> MarketCalendar | None:
    """The ticker's calendar, or None when no calendar knows it."""
    try:
        return calendar_for_ticker(ticker, asset_class)
    except (UnknownCalendarError, ValueError):
        return None


def _session_at(cal: MarketCalendar, when: datetime) -> Session | None:
    day = when.date()
    for d in (day - timedelta(days=1), day, day + timedelta(days=1)):
        s = cal.session(d)
        if s is not None and s.open <= when < s.close:
            return s
    return None


def first_execution(
    cal: MarketCalendar, at: datetime, user_zone: str | None
) -> FirstExecution | None:
    """None while the market is open at ``at``; else the next open."""
    at = ensure_utc(at)
    try:
        if _session_at(cal, at) is not None:
            return None
        opens = cal.next_open(at)
    except CalendarRangeError:
        return None
    return describe_open(opens, cal.time_zone, user_zone)


def describe_open(
    opens_at: datetime, exchange_zone: str | None, user_zone: str | None
) -> FirstExecution:
    """``opens_at`` in the exchange's time and the person's time."""
    exchange = opens_at.astimezone(_zone(exchange_zone))
    local_zone = _zone(user_zone)
    local = opens_at.astimezone(local_zone)
    stamp = f"{local:%H:%M} {local_zone.key}"
    if local.date() != exchange.date():
        stamp = f"{local:%Y-%m-%d} {stamp}"
    return FirstExecution(opens_at, f"{exchange:%Y-%m-%dT%H:%M}", stamp)


def session_phase(cal: MarketCalendar, at: datetime) -> SessionPhase | None:
    """``opening_auction`` in a session's first :data:`PHASE_MINUTES`,
    ``close`` in its last, else None (also while the market is closed)."""
    at = ensure_utc(at)
    try:
        s = _session_at(cal, at)
    except CalendarRangeError:
        return None
    if s is None:
        return None
    edge = timedelta(minutes=PHASE_MINUTES)
    if at < s.open + edge:
        return "opening_auction"
    if at >= s.close - edge:
        return "close"
    return None


def close_between(cal: MarketCalendar, since: datetime, now: datetime) -> datetime | None:
    """The latest session close in ``(since, now]``, or None. A draft made
    at ``since`` crossed it, so its price needs a fresh look."""
    since, now = ensure_utc(since), ensure_utc(now)
    if now <= since:
        return None
    try:
        sessions = cal.sessions(since.date() - timedelta(days=1), now.date() + timedelta(days=1))
    except CalendarRangeError:
        return None
    closes = [s.close for s in sessions if since < s.close <= now]
    return max(closes) if closes else None


def session_over(
    cal: MarketCalendar, placed: datetime, now: datetime, *, opening_auction: bool
) -> bool:
    """Whether the session an order placed at ``placed`` was sent for has
    closed by ``now``.

    An order placed while the market is closed is for the next session,
    whatever the date says. One placed during a session is for that session,
    unless it waits for an ``opening_auction``: that one is for the next
    open. A market that never closes has no auction, so there a day is a
    session. Raises :class:`CalendarRangeError` when the calendar does not
    know the day: the caller must not guess."""
    last = cal.last_closed(now)
    auction = opening_auction and cal.name not in NO_OPENING
    return ensure_utc(placed) < (last.open if auction else last.close)


def submit_window_opens(cal: MarketCalendar, at: datetime, window_minutes: int) -> datetime | None:
    """When a live book's submit window opens next, or None while the
    session or the window is open (an order can go now)."""
    at = ensure_utc(at)
    try:
        if _session_at(cal, at) is not None:
            return None
        opens = cal.next_open(at)
    except CalendarRangeError:
        return None
    window = opens - timedelta(minutes=window_minutes)
    return window if at < window else None


def in_pre_open_rush(cal: MarketCalendar, at: datetime, window_minutes: int) -> bool:
    """From the submit window before an open to the end of the opening
    auction (CHAT-MKT-7): live books send their orders then."""
    at = ensure_utc(at)
    try:
        s = _session_at(cal, at)
        if s is not None:
            return at < s.open + timedelta(minutes=PHASE_MINUTES)
        return cal.next_open(at) - timedelta(minutes=window_minutes) <= at
    except CalendarRangeError:
        return False


def _regular_close(cal: MarketCalendar, day: date, zone: ZoneInfo) -> tuple[int, int] | None:
    """The latest local close time of the sessions around ``day``: a
    session that closes before it is a half day."""
    try:
        around = cal.sessions(day - timedelta(days=10), day + timedelta(days=10))
    except CalendarRangeError:
        return None
    times = [(c.hour, c.minute) for c in (s.close.astimezone(zone) for s in around)]
    return max(times) if times else None


def market_line(cal: MarketCalendar, now: datetime, user_zone: str | None) -> str:
    """One line for the chat's turn context (CHAT-MEM-9, CHAT-MKT-6, 8):
    the market's state today by the calendar, never by the weekday alone."""
    now = ensure_utc(now)
    zone = _zone(cal.time_zone)
    person = _zone(user_zone)
    today = now.astimezone(zone).date()
    name = f"{cal.name} ({zone.key})"

    def both(when: datetime) -> str:
        own = when.astimezone(zone)
        theirs = when.astimezone(person)
        return f"{own:%H:%M} ({theirs:%H:%M} {person.key})"

    try:
        session = cal.session(today)
        nxt = cal.next_open(now)
    except CalendarRangeError:
        return f"Market {name}: the calendar has no sessions for {today}."
    nxt_day = nxt.astimezone(zone)
    next_text = f"next session {nxt_day:%A %Y-%m-%d}, opens {both(nxt)}"
    if session is None:
        if cal.is_regular_weekday(today):
            return f"Market {name}: closed today {today} for an exchange holiday; {next_text}."
        return f"Market {name}: closed today {today} (no session on this weekday); {next_text}."
    half = ""
    regular = _regular_close(cal, today, zone)
    close_local = session.close.astimezone(zone)
    if regular is not None and (close_local.hour, close_local.minute) < regular:
        half = f" Today {today} is a half day: the market closes early at {both(session.close)}."
    if now < session.open:
        return f"Market {name}: opens today {today} at {both(session.open)}.{half}"
    if now >= session.close:
        return f"Market {name}: closed for today {today}; {next_text}.{half}"
    phase = session_phase(cal, now)
    text = f"Market {name}: open now, closes {both(session.close)}.{half}"
    if phase is not None:
        text += (
            f" Session phase: {PHASE_WORDS[phase]} (the first or last {PHASE_MINUTES} minutes):"
            " spreads are often wider."
        )
    return text
