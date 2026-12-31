"""Market calendars (roadmap 12.1): when an exchange is open.

Not to be confused with ``backtest.calendar``, which only knows how many
sessions a year an *asset class* has (for annualizing Sharpe). This module
knows the actual sessions of actual exchanges: holidays, early closes and
open/close instants in UTC, so the scheduler can say "30 minutes after the
NYSE close on trading days" and the tick can skip days its whole universe
is closed.

``MarketCalendar`` is the seam. Exchange sessions come from the
``exchange_calendars`` library behind :class:`ExchangeCalendar`; crypto
trades around the clock on :class:`AlwaysOpenCalendar`. The registry maps
calendar names (ISO MIC codes such as ``XNYS``, plus ``24/7``) to
factories, and :data:`EXCHANGE_CALENDARS` maps our canonical exchange codes
(the ticker suffix in ``AAPL.US``, ``VOD.LSE``) to calendar names. Adding
an exchange is one line in that table; adding a calendar source is one
``register_calendar`` call.

Every instant is a timezone-aware UTC ``datetime``; naive datetimes are
rejected, because a naive "22:00" is exactly the DST bug this module
exists to prevent. Session dates are plain ``date`` objects in the
exchange's own local calendar.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import cast

import numpy as np

from stonks.logging import get_logger

_log = get_logger("stonks.scheduling.calendar")

#: How far ``next_session`` / ``previous_session`` search before giving up.
#: The longest real closures (Chinese New Year, Golden Week) are ~10 days.
_MAX_SEARCH_DAYS = 60


class UnknownCalendarError(KeyError):
    """No calendar is registered (or mapped) under this name or code."""


class CalendarRangeError(ValueError):
    """The date is outside the range the calendar has sessions for."""


@dataclass(frozen=True)
class Session:
    """One trading session: its local date and UTC open/close instants."""

    date: date
    open: datetime
    close: datetime


def ensure_utc(when: datetime) -> datetime:
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError(f"expected a timezone-aware datetime, got naive {when!r}")
    return when.astimezone(UTC)


class MarketCalendar(ABC):
    """When a market trades. Subclasses implement ``session``; the rest
    has defaults built on it (override for speed where the source offers
    a vectorized query)."""

    name: str

    @abstractmethod
    def session(self, day: date) -> Session | None:
        """The session on ``day``, or None when the market is closed."""

    def is_trading_day(self, day: date) -> bool:
        return self.session(day) is not None

    def sessions(self, start: date, end: date) -> list[Session]:
        """Sessions with ``start <= date <= end``, in order."""
        out: list[Session] = []
        day = start
        while day <= end:
            s = self.session(day)
            if s is not None:
                out.append(s)
            day += timedelta(days=1)
        return out

    def holidays(self, start: date, end: date) -> list[date]:
        """Days in ``[start, end]`` that are normally trading days (per
        :meth:`is_regular_weekday`) but have no session."""
        out: list[date] = []
        day = start
        while day <= end:
            if self.is_regular_weekday(day) and self.session(day) is None:
                out.append(day)
            day += timedelta(days=1)
        return out

    def is_regular_weekday(self, day: date) -> bool:
        return day.weekday() < 5

    def next_session(self, after: date) -> Session:
        """The first session strictly after ``after``."""
        day = after
        for _ in range(_MAX_SEARCH_DAYS):
            day += timedelta(days=1)
            s = self.session(day)
            if s is not None:
                return s
        raise CalendarRangeError(f"{self.name}: no session within {_MAX_SEARCH_DAYS}d of {after}")

    def previous_session(self, before: date) -> Session:
        """The last session strictly before ``before``."""
        day = before
        for _ in range(_MAX_SEARCH_DAYS):
            day -= timedelta(days=1)
            s = self.session(day)
            if s is not None:
                return s
        raise CalendarRangeError(f"{self.name}: no session within {_MAX_SEARCH_DAYS}d of {before}")

    def sessions_between(self, start: date, end: date) -> int:
        """How many sessions have ``start <= date < end``."""
        return len(self.sessions(start, end - timedelta(days=1))) if start < end else 0

    def session_offset(self, day: date, n: int) -> date:
        """The session ``n`` sessions after ``day`` (before it when ``n`` is
        negative). A ``day`` without a session first moves to the nearest one:
        the next for a positive ``n``, else the last one before it."""
        step = self.next_session if n > 0 else self.previous_session
        found = day if self.is_trading_day(day) else step(day).date
        for _ in range(abs(n)):
            found = step(found).date
        return found

    def last_closed(self, at: datetime) -> Session:
        """The latest session that closed at or before ``at``."""
        at = ensure_utc(at)
        # a session's local date can be a day ahead of its UTC date
        day = at.date() + timedelta(days=1)
        for _ in range(_MAX_SEARCH_DAYS):
            s = self.session(day)
            if s is not None and s.close <= at:
                return s
            day -= timedelta(days=1)
        raise CalendarRangeError(f"{self.name}: no close within {_MAX_SEARCH_DAYS}d before {at}")

    @property
    def time_zone(self) -> str:
        """The market's own IANA time zone (``UTC`` when it has none), so a
        person can see a market time in the exchange's local hours."""
        return "UTC"

    def next_open(self, after: datetime) -> datetime:
        """The first session open strictly after ``after``."""
        return self._next_edge(ensure_utc(after), lambda s: s.open)

    def next_close(self, after: datetime) -> datetime:
        """The first session close strictly after ``after``."""
        return self._next_edge(ensure_utc(after), lambda s: s.close)

    def is_open_at(self, when: datetime) -> bool:
        when = ensure_utc(when)
        # A session's local date can differ from its UTC date by one day.
        day = when.date()
        for d in (day - timedelta(days=1), day, day + timedelta(days=1)):
            s = self.session(d)
            if s is not None and s.open <= when < s.close:
                return True
        return False

    def _next_edge(self, after: datetime, edge: Callable[[Session], datetime]) -> datetime:
        start = after.date() - timedelta(days=1)
        for s in self.sessions(start, start + timedelta(days=_MAX_SEARCH_DAYS)):
            if edge(s) > after:
                return edge(s)
        raise CalendarRangeError(f"{self.name}: nothing within {_MAX_SEARCH_DAYS}d of {after}")


class AlwaysOpenCalendar(MarketCalendar):
    """Crypto: one session per UTC day, 00:00 to 24:00, every day."""

    name = "24/7"

    def session(self, day: date) -> Session:
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        return Session(day, start, start + timedelta(days=1))

    def is_regular_weekday(self, day: date) -> bool:
        return True


class WeekdayCalendar(MarketCalendar):
    """Monday to Friday, whole UTC days: how business days are counted where
    no exchange calendar can say."""

    name = "weekdays"

    def session(self, day: date) -> Session | None:
        if day.weekday() >= 5:
            return None
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        return Session(day, start, start + timedelta(days=1))

    def sessions_between(self, start: date, end: date) -> int:
        return int(np.busday_count(start, end)) if start < end else 0


class ExchangeCalendar(MarketCalendar):
    """An exchange calendar from the ``exchange_calendars`` library.

    The library's types (pandas Timestamps, its own exceptions) stay in
    here. Its sessions cover a finite window (by default 20 years back to
    one year ahead); dates outside it raise :class:`CalendarRangeError`
    rather than guessing.
    """

    def __init__(self, code: str, start: date | None = None, end: date | None = None) -> None:
        """``start`` / ``end`` widen (or narrow) the library's default window."""
        import exchange_calendars as xc

        kwargs = {}
        if start is not None:
            kwargs["start"] = start.isoformat()
        if end is not None:
            kwargs["end"] = end.isoformat()
        try:
            self._cal = xc.get_calendar(code, **kwargs)
        except xc.errors.InvalidCalendarName as exc:
            raise UnknownCalendarError(code) from exc
        except ValueError as exc:
            # An upstream data bug can make one calendar impossible to build
            # (exchange-calendars 4.13.3: XTAE's old Sunday special closes
            # "are not sessions"). Treat that calendar as unknown, which the
            # callers already handle conservatively, instead of crashing.
            if "are not sessions" not in str(exc):
                raise
            _log.warning("calendar_build_failed", calendar=code, error=str(exc)[:200])
            raise UnknownCalendarError(code) from exc
        self.name = code
        self._first = self._cal.first_session.date()
        self._last = self._cal.last_session.date()
        self._weekmask = self._cal.weekmask  # e.g. "1111100"
        self._days = self._cal.sessions.to_numpy().astype("datetime64[D]")

    def _check(self, day: date) -> None:
        if not self._first <= day <= self._last:
            raise CalendarRangeError(
                f"{self.name} has sessions from {self._first} to {self._last}, not {day}"
            )

    def session(self, day: date) -> Session | None:
        import pandas as pd

        self._check(day)
        ts = pd.Timestamp(day)
        if not self._cal.is_session(ts):
            return None
        open_, close = self._cal.session_open_close(ts)
        return Session(day, open_.to_pydatetime(), close.to_pydatetime())

    def sessions(self, start: date, end: date) -> list[Session]:
        import pandas as pd

        start = max(start, self._first)
        end = min(end, self._last)
        if start > end:
            return []
        frame = self._cal.schedule.loc[pd.Timestamp(start) : pd.Timestamp(end)]
        return [
            Session(idx.date(), row.open.to_pydatetime(), row.close.to_pydatetime())
            for idx, row in frame.iterrows()
        ]

    def sessions_between(self, start: date, end: date) -> int:
        if start >= end:
            return 0
        self._check(start)
        self._check(end - timedelta(days=1))
        first, stop = np.searchsorted(self._days, np.array([start, end], dtype="datetime64[D]"))
        return int(stop - first)

    def session_offset(self, day: date, n: int) -> date:
        self._check(day)
        at = np.datetime64(day, "D")
        if n > 0:
            i = int(np.searchsorted(self._days, at, side="left")) + n
        else:
            i = int(np.searchsorted(self._days, at, side="right")) - 1 + n
        if not 0 <= i < len(self._days):
            raise CalendarRangeError(f"{self.name}: no session {n} sessions from {day}")
        return cast(date, self._days[i].item())

    def is_regular_weekday(self, day: date) -> bool:
        return self._weekmask[day.weekday()] == "1"

    @property
    def time_zone(self) -> str:
        return str(self._cal.tz)

    @property
    def first_session(self) -> date:
        return self._first

    @property
    def last_session(self) -> date:
        return self._last


# ---- registry ------------------------------------------------------------------

CalendarFactory = Callable[[], MarketCalendar]

#: The US exchange calendar covers backtest history too (the library's
#: default window is only 20 years back): it is the one calendar both the
#: scheduler and calendar-timed strategies (``features.sessions``) read.
US_CALENDAR = "XNYS"
US_CALENDAR_WINDOW = (date(1970, 1, 1), date(2040, 12, 31))

_FACTORIES: dict[str, CalendarFactory] = {
    "24/7": AlwaysOpenCalendar,
    US_CALENDAR: lambda: ExchangeCalendar(US_CALENDAR, *US_CALENDAR_WINDOW),
}
_INSTANCES: dict[str, MarketCalendar] = {}
_LOCK = threading.Lock()


def register_calendar(name: str, factory: CalendarFactory) -> None:
    """Register (or replace) the calendar behind ``name``."""
    with _LOCK:
        _FACTORIES[name] = factory
        _INSTANCES.pop(name, None)


def get_calendar(name: str) -> MarketCalendar:
    """The calendar registered as ``name``; any other name is looked up in
    ``exchange_calendars`` (ISO MIC codes such as ``XNYS``). Instances are
    cached: building an exchange calendar takes a moment."""
    with _LOCK:
        cached = _INSTANCES.get(name)
        if cached is not None:
            return cached
        factory = _FACTORIES.get(name)
        cal = factory() if factory is not None else ExchangeCalendar(name)
        _INSTANCES[name] = cal
        return cal


#: Our canonical exchange codes (ticker suffixes) -> calendar names.
EXCHANGE_CALENDARS: dict[str, str] = {
    "US": "XNYS",
    "NYSE": "XNYS",
    "NASDAQ": "XNYS",
    "LSE": "XLON",
    "XETRA": "XETR",
    "F": "XFRA",
    "PA": "XPAR",
    "AS": "XAMS",
    "BR": "XBRU",
    "LS": "XLIS",
    "MC": "XMAD",
    "MI": "XMIL",
    "SW": "XSWX",
    "VI": "XWBO",
    "CO": "XCSE",
    "ST": "XSTO",
    "OL": "XOSL",
    "HE": "XHEL",
    "WAR": "XWAR",
    "IR": "XDUB",
    "TO": "XTSE",
    "V": "XTSE",
    "AU": "XASX",
    "HK": "XHKG",
    "SHG": "XSHG",
    "SHE": "XSHG",
    "KO": "XKRX",
    "KQ": "XKRX",
    "NSE": "XBOM",
    "BSE": "XBOM",
    "SA": "BVMF",
    "MX": "XMEX",
    "JSE": "XJSE",
    "TA": "XTAE",
    # Virtual exchanges for non-equity classes.
    "CC": "24/7",
    "COMM": "CMES",
    "GBOND": "24/5",
    "FOREX": "24/5",
}

#: Calendars of markets that trade around the clock: they have no opening
#: auction an order could wait for.
NO_OPENING: frozenset[str] = frozenset({"24/7", "24/5"})

#: Asset classes whose calendar doesn't depend on the listing exchange.
ASSET_CLASS_CALENDARS: dict[str, str] = {"crypto": "24/7"}


def calendar_for_exchange(code: str) -> MarketCalendar:
    name = EXCHANGE_CALENDARS.get(code.upper())
    if name is None:
        raise UnknownCalendarError(f"no calendar mapped for exchange {code!r}")
    return get_calendar(name)


def calendar_for_ticker(ticker: str, asset_class: str | None = None) -> MarketCalendar:
    """By asset class when it fixes the calendar (crypto), else by the
    ticker's exchange suffix (``AAPL.US`` -> NYSE)."""
    if asset_class in ASSET_CLASS_CALENDARS:
        return get_calendar(ASSET_CLASS_CALENDARS[asset_class])
    if "." not in ticker:
        raise UnknownCalendarError(f"{ticker!r} has no exchange suffix")
    return calendar_for_exchange(ticker.rsplit(".", 1)[1])


# ---- business days -------------------------------------------------------------
#
# The one place that counts a market's business days. ``market`` is one of our
# exchange codes (``US``, ``LSE``) or a calendar name (``XNYS``). Its own
# sessions count, holidays left out. Monday to Friday counts instead for a
# market that never closes, for one no calendar knows and for a day outside
# the calendar.

_WEEKDAYS = WeekdayCalendar()


def _business_calendar(market: str) -> MarketCalendar:
    name = EXCHANGE_CALENDARS.get(market.upper(), market)
    if name in NO_OPENING:
        return _WEEKDAYS
    try:
        return get_calendar(name)
    except UnknownCalendarError:
        return _WEEKDAYS


def weekdays_between(start: date, end: date) -> int:
    """How many days from Monday to Friday have ``start <= day < end``."""
    return _WEEKDAYS.sessions_between(start, end)


def business_days_between(market: str, start: date, end: date) -> int:
    """How many business days of ``market`` have ``start <= day < end``."""
    try:
        return _business_calendar(market).sessions_between(start, end)
    except CalendarRangeError:
        return weekdays_between(start, end)


def business_day_offset(market: str, day: date, n: int) -> date:
    """``day`` moved by ``n`` business days of ``market``, as
    :meth:`MarketCalendar.session_offset` counts them."""
    try:
        return _business_calendar(market).session_offset(day, n)
    except CalendarRangeError:
        return _WEEKDAYS.session_offset(day, n)


def exchange_zone(ticker: str, asset_class: str | None = None) -> str | None:
    """The ticker's exchange time zone, or None when no calendar knows it."""
    try:
        return calendar_for_ticker(ticker, asset_class).time_zone
    except (UnknownCalendarError, ValueError):
        return None


def trading_calendars(
    universe: Iterable[str], asset_classes: Mapping[str, str]
) -> tuple[list[MarketCalendar], list[str]]:
    """The distinct calendars a universe trades on, plus the tickers that
    couldn't be placed on any calendar."""
    by_name: dict[str, MarketCalendar] = {}
    unknown: list[str] = []
    for ticker in universe:
        try:
            cal = calendar_for_ticker(ticker, asset_classes.get(ticker))
        except UnknownCalendarError:
            unknown.append(ticker)
            continue
        by_name.setdefault(cal.name, cal)
    return list(by_name.values()), unknown


def universe_trades_on(
    universe: Sequence[str], day: date, asset_classes: Mapping[str, str]
) -> bool:
    """True when any instrument in ``universe`` has a session on ``day``.

    Conservative on purpose: an empty universe, a ticker with no known
    calendar, or a date outside a calendar's range all count as trading,
    so a calendar gap can never silently stop the book from trading.
    """
    if not universe:
        return True
    calendars, unknown = trading_calendars(universe, asset_classes)
    if unknown:
        return True
    for cal in calendars:
        try:
            if cal.is_trading_day(day):
                return True
        except CalendarRangeError:
            return True
    return False


def last_closed_session(ticker: str, asset_class: str | None, at: datetime) -> date | None:
    """The date of ``ticker``'s latest session that closed at or before
    ``at``: the daily bar a tick running at ``at`` should see (TO-10).
    ``None`` when the ticker has no known calendar or ``at`` is outside it."""
    at = ensure_utc(at)
    try:
        return calendar_for_ticker(ticker, asset_class).last_closed(at).date
    except (UnknownCalendarError, CalendarRangeError):
        return None


def bars_due(
    tickers: Iterable[str], asset_classes: Mapping[str, str], at: datetime
) -> dict[str, date]:
    """:func:`last_closed_session` per ticker, leaving out tickers without
    a known calendar (no requirement for them)."""
    out: dict[str, date] = {}
    for ticker in tickers:
        due = last_closed_session(ticker, asset_classes.get(ticker), at)
        if due is not None:
            out[ticker] = due
    return out


class TickerSessionCalendar:
    """The ingest quality checker's calendar (``sessions(ticker, start,
    end)``, see ``stonks.ingest.quality``) over these market calendars:
    each ticker's session dates on its exchange's calendar, or ``None``
    (the checker then skips the gap rule) when the ticker has no known
    calendar or the range is outside it."""

    def sessions(self, ticker: str, start: date, end: date) -> list[date] | None:
        try:
            cal = calendar_for_ticker(ticker)
            return [s.date for s in cal.sessions(start, end)]
        except (UnknownCalendarError, CalendarRangeError):
            return None
