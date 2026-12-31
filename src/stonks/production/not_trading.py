"""Names that no longer trade (REQ-LEAD-BRK-14, P13, P14).

A stock or fund can be delisted, taken over or suspended while a portfolio
holds it. Three things follow, and this module gives the one answer they
all read:

- **No new buy.** The tick, a manual order and the submit window leave out
  an order that opens or grows a position in such a name. Closing orders
  always go out (P28).
- **The holding stays** at its last price, with that price's date and the
  words "No longer trading".
- **Its cash or new shares are booked only when the broker reports them.**
  Nothing here writes to a book.

How a name is judged on a day:

- ``delisted`` or ``taken_over``: its profile says so from that day on
  (``is_delisted``, ``delisted_date``, ``delisting_reason``). A profile the
  prices contradict (a bar after the date, or on the newest session of a
  name with no date) is a reused code or an old flag, and is not believed.
- ``suspended``: its newest closed session has no bar although its market
  traded. That needs evidence, because a late price looks the same: nearly
  every other name fetched the same way has the bar, and this name had one
  on nearly every session of the month before. A fund publishes its price
  up to a day later, so it is judged one session further back. A bar our
  own checks set aside means the name did trade.

Names in ``daily`` (the trading universe) get their bars each evening. Any
other name gets its bar with its whole exchange at night, so it is judged
on the newest session that load covered.

Crypto trades around the clock with no delisting date, and an option ends
at its expiry, so neither is judged here.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Literal, cast

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.instruments import market_of
from stonks.core.interval import Interval
from stonks.core.options import is_option_id
from stonks.logging import get_logger
from stonks.store.bars import prices_relation
from stonks.store.listings import traded_since

if TYPE_CHECKING:  # pragma: no cover
    from stonks.production.universe import TickUniverse
    from stonks.store.lake import DuckDBLake

__all__ = [
    "NotTrading",
    "NotTradingReader",
    "NotTradingReason",
    "fetched_every_evening",
    "find_not_trading",
    "not_trading_reader",
]

_log = get_logger("stonks.production.not_trading")

NotTradingReason = Literal["delisted", "taken_over", "suspended"]

DAILY = Interval.DAY_1

#: Fewest names with a bar that show a market traded: among the names
#: fetched each evening, and among a whole exchange.
MIN_DAILY = 3
MIN_WHOLE_MARKET = 20
#: How many closed sessions back the newest loaded one is looked for.
SESSIONS_BACK = 5
#: Calendar days of a name's own history that show it trades every session,
#: and the share of those sessions that must have a bar.
REGULAR_DAYS = 28
REGULAR_SHARE = 0.9


@dataclass(frozen=True)
class NotTrading:
    ticker: str
    reason: NotTradingReason
    #: The day of its newest stored daily price, ``None`` without one.
    last_price_date: date | None

    @property
    def why(self) -> str:
        """Plain words for a refusal, a hold or an alert, with no full stop."""
        if self.reason == "taken_over":
            text = f"{self.ticker} was taken over and no longer trades"
        elif self.reason == "delisted":
            text = f"{self.ticker} was taken off its exchange and no longer trades"
        else:
            return (
                f"{self.ticker} has had no price since {_day(self.last_price_date)} although "
                "its market traded, so it may be suspended"
            )
        if self.last_price_date is None:
            return text
        return f"{text}. Its last price is from {_day(self.last_price_date)}"


def _day(day: date | None) -> str:
    return "an unknown day" if day is None else f"{day.day} {day:%B %Y}"


@dataclass(frozen=True)
class _Name:
    asset_class: str
    is_delisted: bool
    delisted_date: date | None
    taken_over: bool
    is_fund: bool


def find_not_trading(
    lake: DuckDBLake,
    tickers: Iterable[str],
    as_of: date,
    *,
    daily: Collection[str] = (),
    now: datetime | None = None,
    last_dates: Mapping[str, date] | None = None,
) -> dict[str, NotTrading]:
    """The ``tickers`` that no longer trade on ``as_of`` (module doc).
    ``daily``: the names whose bars are fetched every evening.
    ``last_dates``: the newest bar day per ticker, when the caller already
    read them."""
    asked = sorted({t for t in tickers if t and not is_option_id(t)})
    if not asked:
        return {}
    names = _names(lake, asked)
    judged = [t for t in asked if t in names and names[t].asset_class != "crypto"]
    if not judged:
        return {}
    last = _last_dates(lake, judged, as_of) if last_dates is None else last_dates
    end_of_day = datetime.combine(as_of + timedelta(days=1), time(), UTC)
    at = min(now or SYSTEM_CLOCK.now(), end_of_day)
    due = {t: _closed_before(t, names[t].asset_class, at) for t in judged}
    out: dict[str, NotTrading] = {}
    missing: list[str] = []
    for ticker in judged:
        name, seen, session = names[ticker], last.get(ticker), due[ticker]
        if _gone(name, seen, session, as_of):
            reason: NotTradingReason = "taken_over" if name.taken_over else "delisted"
            out[ticker] = NotTrading(ticker, reason, seen)
        elif seen is not None and session is not None and seen < session:
            missing.append(ticker)
    for ticker in _suspended(lake, missing, names, last, due, daily):
        out[ticker] = NotTrading(ticker, "suspended", last[ticker])
    return dict(sorted(out.items()))


#: The names of those asked that no longer trade at a time, each with why.
NotTradingReader = Callable[[Sequence[str], datetime], Mapping[str, str]]


def fetched_every_evening(lake: DuckDBLake, universe: TickUniverse, as_of: date) -> list[str]:
    """The names of ``[production].universe`` on ``as_of``, the ``daily`` of
    :func:`find_not_trading`. Empty when a stored universe has no members."""
    from stonks.production.universe import resolve_tick_universe

    try:
        return resolve_tick_universe(lake, universe, as_of)
    except KeyError:
        return []


def not_trading_reader(
    open_lake: Callable[[], AbstractContextManager[Any]], universe: TickUniverse = ()
) -> NotTradingReader:
    """:func:`find_not_trading` over a lake opened only when asked, with
    ``universe`` as :func:`fetched_every_evening` reads it. Never raises: a
    lake that cannot be read names nothing."""

    def read(tickers: Sequence[str], at: datetime) -> Mapping[str, str]:
        if not tickers:
            return {}
        try:
            with open_lake() as lake:
                day = at.astimezone(UTC).date()
                daily = fetched_every_evening(lake, universe, day)
                found = find_not_trading(lake, tickers, day, daily=daily, now=at)
        except Exception as exc:
            _log.warning("not_trading.unreadable", error=str(exc))
            return {}
        return {t: n.why for t, n in found.items()}

    return read


def _gone(name: _Name, seen: date | None, session: date | None, as_of: date) -> bool:
    if name.delisted_date is not None:
        return name.delisted_date <= as_of and (seen is None or seen <= name.delisted_date)
    if not name.is_delisted:
        return False
    return seen is None or session is None or seen < session


def _names(lake: DuckDBLake, tickers: list[str]) -> dict[str, _Name]:
    frame = lake.sql(
        "SELECT id, asset_class, COALESCE(is_delisted, FALSE) AS gone, delisted_date,"
        " COALESCE(delisting_reason, '') = 'merger' AS merged,"
        " COALESCE(security_type, '') = 'fund' AS fund"
        " FROM instruments WHERE id = ANY(?)",
        [tickers],
    )
    return {
        str(r["id"]): _Name(
            asset_class=str(r["asset_class"]),
            is_delisted=bool(r["gone"]),
            delisted_date=None if pd.isna(r["delisted_date"]) else _as_date(r["delisted_date"]),
            taken_over=bool(r["merged"]),
            is_fund=bool(r["fund"]),
        )
        for r in frame.to_dict("records")
    }


def _last_dates(lake: DuckDBLake, tickers: list[str], as_of: date) -> dict[str, date]:
    frame = lake.sql(
        f"SELECT ticker, MAX(date) AS date FROM {prices_relation(lake, tickers)}"
        " WHERE ticker = ANY(?) AND date <= ? GROUP BY ticker",
        [tickers, as_of],
    )
    return {str(r["ticker"]): _as_date(r["date"]) for r in frame.to_dict("records")}


def _as_date(value: Any) -> date:
    return cast(date, pd.Timestamp(value).date())


def _closed_before(ticker: str, asset_class: str, at: datetime) -> date | None:
    from stonks.scheduling.calendar import last_closed_session

    return last_closed_session(ticker, asset_class, at)


def _session_before(day: date, ticker: str, asset_class: str) -> date | None:
    return _closed_before(ticker, asset_class, datetime.combine(day, time(), UTC))


def _suspended(
    lake: DuckDBLake,
    missing: Sequence[str],
    names: Mapping[str, _Name],
    last: Mapping[str, date],
    due: Mapping[str, date | None],
    daily: Collection[str],
) -> list[str]:
    """The ``missing`` names whose own market shows they should have traded."""
    if not missing:
        return []
    fetched_daily = set(daily)
    loaded: dict[tuple[str, date], tuple[date | None, date | None]] = {}
    found: list[str] = []
    for ticker in missing:
        session = due[ticker]
        assert session is not None
        market = market_of(ticker)
        if (market, session) not in loaded:
            loaded[market, session] = _loaded_sessions(
                lake, market, ticker, names[ticker].asset_class, session, fetched_daily
            )
        evening, whole = loaded[market, session]
        covered = [d for d in (evening if ticker in fetched_daily else None, whole) if d]
        if not covered:
            continue
        expected: date | None = max(covered)
        if names[ticker].is_fund:
            expected = _session_before(max(covered), ticker, names[ticker].asset_class)
        if expected is not None and last[ticker] < expected:
            found.append(ticker)
    return _regular(lake, _not_set_aside(lake, found, last, due), names, last)


def _not_set_aside(
    lake: DuckDBLake,
    tickers: list[str],
    last: Mapping[str, date],
    due: Mapping[str, date | None],
) -> list[str]:
    """Those with no quarantined bar since their last good one."""
    out: list[str] = []
    for ticker in tickers:
        since, until = last[ticker] + timedelta(days=1), due[ticker]
        if not lake.quarantine_counts([ticker], DAILY, since, until):
            out.append(ticker)
    return out


def _loaded_sessions(
    lake: DuckDBLake,
    market: str,
    ticker: str,
    asset_class: str,
    session: date,
    daily: Collection[str],
) -> tuple[date | None, date | None]:
    """The newest recent session whose bars are in: for the names fetched
    each evening, and for the whole market. A session is in when about as
    many names have its bar as had the one before it."""
    days = [session]
    while len(days) <= SESSIONS_BACK:
        before = _session_before(days[-1], ticker, asset_class)
        if before is None:
            return None, None
        days.append(before)
    counts = traded_since(lake, market, days, daily)
    evening = whole = None
    for i in reversed(range(SESSIONS_BACK)):  # the newest last, so it wins
        (daily_now, other_now), (daily_before, other_before) = counts[i], counts[i + 1]
        late = daily_before - daily_now
        if daily_now >= MIN_DAILY and late <= max(1, daily_before // 10):
            evening = days[i]
        if other_now >= MIN_WHOLE_MARKET and other_now * 2 >= other_before:
            whole = days[i]
    return evening, whole


def _regular(
    lake: DuckDBLake,
    tickers: Sequence[str],
    names: Mapping[str, _Name],
    last: Mapping[str, date],
) -> list[str]:
    """Those with a bar on nearly every session of their last month, so a
    fund or a small stock that often skips a day is never called suspended."""
    from stonks.scheduling.calendar import CalendarRangeError, calendar_for_ticker

    out: list[str] = []
    for ticker in tickers:
        end = last[ticker]
        start = end - timedelta(days=REGULAR_DAYS)
        try:
            calendar = calendar_for_ticker(ticker, names[ticker].asset_class)
            sessions = len(calendar.sessions(start, end))
        except CalendarRangeError:
            continue
        frame = lake.sql(
            f"SELECT COUNT(DISTINCT date) AS n FROM {prices_relation(lake, [ticker])}"
            " WHERE ticker = ? AND date BETWEEN ? AND ?",
            [ticker, start, end],
        )
        if sessions and int(frame["n"].iloc[0]) >= REGULAR_SHARE * sessions:
            out.append(ticker)
    return out
