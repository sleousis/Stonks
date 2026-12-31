"""InstrumentService: the facts the instrument page shows next to the chart
(REQ-UNIV-MKT-9).

One read gathers what was spread over Charts, Calendar and Data: the
profile (name, sector, industry, exchange, currency, country, website,
description), the next earnings and ex-dividend dates, recent current
reports (8-K) and news, the stored universes it is a member of today, and
the person's own screens that matched it on their last run.

Every part is read on its own: one missing table (an older lake, no
calendar plan) leaves that part empty and never fails the page (P49).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.calendars.models import DividendEvent, EarningsEvent, FilingEvent, NewsItem
from stonks.calendars.store import CalendarStore
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger

_log = get_logger("stonks.instrument")

#: How far ahead the next earnings and ex-dividend dates are looked for.
LOOK_AHEAD_DAYS = 120
#: How far back filings are listed, and how many of each list.
FILINGS_DAYS = 90
MAX_FILINGS = 10
MAX_NEWS = 10
MAX_LINKS = 50


class InstrumentProfileView(BaseModel):
    id: str
    name: str | None = None
    asset_class: str | None = None
    security_type: str | None = None
    exchange: str | None = None
    currency: str | None = None
    country: str | None = None
    sector: str | None = None
    industry: str | None = None
    ipo_date: date | None = None
    is_delisted: bool | None = None
    web_url: str | None = None
    description: str | None = None


class UniverseLink(BaseModel):
    id: str
    name: str | None = None


class ScreenLink(BaseModel):
    id: str
    name: str
    #: The day the screen first matched it, on its alert runs.
    since: date


class InstrumentOverview(BaseModel):
    profile: InstrumentProfileView
    #: The day the page was read for: the sector known then, events from it
    #: on, filings before it and universe membership on it (REQ-API-LIST-5).
    as_of: date
    next_earnings: EarningsEvent | None = None
    next_dividend: DividendEvent | None = None
    filings: list[FilingEvent] = []
    news: list[NewsItem] = []
    #: Stored universes it is a member of today.
    universes: list[UniverseLink] = []
    #: Your screens (with alerts on) that matched it on their last run.
    screens: list[ScreenLink] = []


def _utcnow() -> datetime:
    return SYSTEM_CLOCK.now()


class InstrumentService:
    def __init__(
        self,
        context: AppContext,
        *,
        clock: Callable[[], datetime] = _utcnow,
        universe_filter: Callable[[Principal, list[str]], list[str]] | None = None,
    ) -> None:
        self._ctx = context
        self._clock = clock
        #: Keeps the universe ids a person may see (REQ-UNIV-SET-23).
        self._filter = universe_filter

    def overview(
        self, principal: Principal, ticker: str, *, as_of: date | None = None
    ) -> InstrumentOverview:
        """The instrument page on ``as_of`` (default today). A past day
        takes the sector label known then (P12)."""
        require(principal, Permission.READ)
        today = as_of or self._clock().date()
        with self._ctx.lake() as lake:
            profile = _profile(lake, ticker)
            if profile is None:
                raise NotFoundError(f"no instrument {ticker!r}")
            if as_of is not None:
                profile.sector = _safe(lambda: _sector_on(lake, ticker, as_of), profile.sector)
            store = CalendarStore(lake)
            out = InstrumentOverview(profile=profile, as_of=today)
            ahead = today + timedelta(days=LOOK_AHEAD_DAYS)
            out.next_earnings = _first(
                _safe(lambda: store.earnings(today, ahead, tickers=[ticker]), [])
            )
            out.next_dividend = _first(
                _safe(lambda: store.dividends(today, ahead, tickers=[ticker]), [])
            )
            filings = _safe(
                lambda: store.filings(
                    today - timedelta(days=FILINGS_DAYS), today, tickers=[ticker]
                ),
                [],
            )
            out.filings = list(reversed(filings))[:MAX_FILINGS]
            out.news = _safe(lambda: store.news([ticker], limit=MAX_NEWS), [])
            universes = _safe(lambda: _universes(lake, ticker, today), [])
        if self._filter is not None:
            allowed = set(self._filter(principal, [u.id for u in universes]))
            universes = [u for u in universes if u.id in allowed]
        out.universes = universes[:MAX_LINKS]
        with self._ctx.state() as state:
            out.screens = _safe(lambda: _screens(state, principal.user_id, ticker), [])
        return out


def _sector_on(lake: Any, ticker: str, day: date) -> str | None:
    """The sector label of ``ticker`` known on ``day`` (instrument_sector_versions)."""
    from stonks.factors.style import sector_labels

    labels = sector_labels(lake, [ticker], pd.DatetimeIndex([pd.Timestamp(day)]))
    value = labels.iloc[0][ticker] if not labels.empty else None
    return value if isinstance(value, str) and value else None


def _first[T](items: list[T]) -> T | None:
    return items[0] if items else None


def _safe[T](read: Callable[[], T], default: T) -> T:
    try:
        return read()
    except Exception as exc:
        _log.warning("instrument.part_failed", error=type(exc).__name__)
        return default


def _profile(lake: Any, ticker: str) -> InstrumentProfileView | None:
    df = lake.sql(
        "SELECT id, name, asset_class, security_type, exchange, currency, country_iso AS country,"
        " sector, industry, ipo_date, is_delisted, web_url, description"
        " FROM instruments WHERE id = ?",
        [ticker],
    )
    if df.empty:
        return None
    record = {k: _plain(v) for k, v in df.to_dict(orient="records")[0].items()}
    url = record.get("web_url")
    if url and not str(url).lower().startswith(("http://", "https://")):
        record["web_url"] = None  # only web links, never javascript: or file:
    return InstrumentProfileView(**record)


def _plain(value: Any) -> Any:
    """A lake cell as a plain value: missing as ``None``, a timestamp as a date."""
    if value is None or (not isinstance(value, str | bool) and bool(pd.isna(value))):
        return None
    if isinstance(value, pd.Timestamp | datetime):
        return value.date()
    return value


def _universes(lake: Any, ticker: str, today: date) -> list[UniverseLink]:
    df = lake.sql(
        "SELECT DISTINCT m.universe_id AS id, d.name AS name FROM universe_membership m"
        " LEFT JOIN universe_definitions d ON d.id = m.universe_id"
        " WHERE m.ticker = ? AND m.start_date <= ? AND (m.end_date IS NULL OR m.end_date > ?)"
        " ORDER BY m.universe_id",
        [ticker, today, today],
    )
    return [
        UniverseLink(id=r["id"], name=r["name"] if isinstance(r["name"], str) else None)
        for r in df.to_dict(orient="records")
    ]


def _screens(state: Any, user_id: str, ticker: str) -> list[ScreenLink]:
    rows = state.sql(
        "SELECT s.id, s.name, m.since FROM screen_alert_matches m"
        " JOIN screens s ON s.id = m.screen_id"
        " WHERE s.owner_id = ? AND m.ticker = ? ORDER BY s.name LIMIT ?",
        [user_id, ticker, MAX_LINKS],
    )
    return [
        ScreenLink(id=r["id"], name=r["name"], since=date.fromisoformat(r["since"][:10]))
        for r in rows
    ]
