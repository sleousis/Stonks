"""TodayMarketsService: the markets part of the Today page (REQ-UX-TODAY-12
to 15).

One read for one person: what moved in what they hold and watch, with the
dated facts around each move, whether the exchanges they use are open, a few
index charts, and the headlines. Today asks for it once, on the connection
that already carries its first screen, so the page pays for no extra call.

Everything comes from what is stored. Nothing is fetched from a vendor, and
nothing is guessed: ``missing`` names each kind of data the lake does not
hold, so the page can say so. Every part is read on its own. One missing
table (an older lake, a free data plan) leaves that part empty and never
fails the page (P49). A read that broke is named in ``unread`` instead, so
the page never says that stored data does not exist.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any, Literal

import duckdb
import pandas as pd
from pydantic import BaseModel, Field, computed_field

from stonks.app.context import AppContext
from stonks.app.market_breadth import read_closes
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.calendars.models import DividendEvent, EarningsEvent, FilingEvent, NewsItem
from stonks.calendars.store import CalendarStore
from stonks.calendars.tracking import held_tickers, owned_portfolio_ids, watchlist_tickers
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.options import parse_contract_id
from stonks.logging import get_logger
from stonks.scheduling.calendar import calendar_for_ticker
from stonks.today.exchanges import ExchangeState, exchange_states
from stonks.today.headlines import Headline, headlines
from stonks.today.indices import IndexLine, index_lines, wanted_indices
from stonks.today.moves import (
    Move,
    MoveReason,
    measure_moves,
    move_reasons,
    move_window,
    recent_moves,
    unusualness,
)
from stonks.today.settings import TodaySettings

_log = get_logger("stonks.today")

#: Most followed instruments one read covers, held ones first.
MAX_FOLLOWED = 500
#: Names listed without a recent price. The page counts the rest.
MAX_UNPRICED = 6
#: News rows read for the headlines, before stories are joined.
NEWS_ROWS = 300
#: News rows read for each move, in case the newest has no usable title.
NEWS_PER_MOVE = 3

MissingKind = Literal["prices", "calendars", "news", "indices"]
_KINDS: tuple[MissingKind, ...] = ("prices", "calendars", "news", "indices")


class Mover(BaseModel):
    ticker: str
    name: str | None = None
    held: bool = Field(description="In one of your portfolios, else only on a watchlist.")
    last: float = Field(description="The last stored close.")
    currency: str | None = None
    change_pct: float = Field(description="Between the last two closes (0.012 = 1.2 %).")
    usual_pct: float | None = Field(
        description="The average size of its daily change before that. Null with too few days."
    )
    previous_day: date
    day: date = Field(description="The day of the last close.")
    reasons: list[MoveReason] = Field(
        description="Dated facts between the two closes. They may explain the move, nothing "
        "says they do."
    )


class TodayMarketsView(BaseModel):
    read_at: UtcDatetime
    held: int = Field(description="Instruments your portfolios hold.")
    watched: int = Field(description="Instruments only on your watchlists.")
    movers: list[Mover] = Field(
        description="Held ones first, then watched. The most unusual move comes first."
    )
    quiet: int = Field(
        description="Followed instruments with a recent price that are not listed: they stand out less."
    )
    unpriced: list[str] = Field(
        description="Followed instruments without a recent price, the first few."
    )
    unpriced_count: int
    exchanges: list[ExchangeState]
    follows_exchanges: bool = Field(
        description="The exchanges are the ones you use. False: the usual ones, for a start."
    )
    indices: list[IndexLine]
    headlines: list[Headline]
    headlines_about: Literal["followed", "market"] = Field(
        description="followed: what you hold and watch. market: the index charts, while you "
        "follow nothing."
    )
    missing: list[MissingKind] = Field(
        description="Kinds of data the lake holds nothing of, so the page can say so."
    )
    unread: list[MissingKind] = Field(
        description="Kinds of data whose read broke this time. They may well be stored, so "
        "nothing here says there are none."
    )

    @computed_field(
        description="The last price day behind the moves and the charts; null without any "
        "(REQ-API-CORE-18)."
    )
    @property
    def data_as_of(self) -> date | None:
        days = [m.day for m in self.movers] + [i.as_of for i in self.indices]
        return max(days) if days else None


class TodayMarketsService:
    def __init__(self, context: AppContext, *, clock: Clock = SYSTEM_CLOCK) -> None:
        self._ctx = context
        self.clock = clock

    def view(self, principal: Principal) -> TodayMarketsView:
        """The markets part of Today for ``principal``."""
        require(principal, Permission.READ)
        settings = self._ctx.settings.today
        now = self.clock.now()
        with self._ctx.state() as state:
            owned = owned_portfolio_ids(state, principal.user_id)
            held = _instruments(held_tickers(state, owned))
            listed = _instruments(watchlist_tickers(state, principal.user_id))
        held = held[:MAX_FOLLOWED]
        watched = [t for t in listed if t not in set(held)][: MAX_FOLLOWED - len(held)]
        followed = held + watched
        with self._ctx.lake() as lake:
            return _view(lake, settings, held, watched, followed, now)


def _view(
    lake: Any,
    settings: TodaySettings,
    held: list[str],
    watched: list[str],
    followed: list[str],
    now: datetime,
) -> TodayMarketsView:
    parts = _Parts()
    classes: dict[str, str] = _part(lambda: lake.get_asset_classes(followed), {})
    exchanges = _part(
        lambda: exchange_states(
            followed,
            classes,
            now,
            fallback=settings.default_exchanges,
            limit=settings.max_exchanges,
        ),
        [],
    )
    uses = any(s.instruments for s in exchanges)
    specs = wanted_indices(settings.indices, [s.calendar for s in exchanges] if uses else [])
    index_tickers = [t for spec in specs for t in spec.tickers]
    closes = parts.read(
        "prices", lambda: _closes(lake, [*followed, *index_tickers], settings, now), _NO_CLOSES
    )
    recent = recent_moves(
        measure_moves(
            closes.loc[closes["ticker"].isin(followed), :], usual_days=settings.usual_days
        ),
        max_gap_days=settings.max_gap_days,
    )
    picked = _picked(recent, held, watched, settings)
    lines: list[IndexLine] = parts.read(
        "indices",
        lambda: index_lines(
            specs,
            closes,
            sessions=settings.index_sessions,
            limit=settings.max_indices,
            max_gap_days=settings.max_gap_days,
        ),
        [],
    )
    about = followed or [line.ticker for line in lines] or index_tickers
    store = CalendarStore(lake)
    since = now.date() - timedelta(days=settings.headline_days)
    news: list[NewsItem] = parts.read(
        "news",
        lambda: store.news(about, limit=NEWS_ROWS, since=since, per_ticker=settings.max_headlines),
        [],
    )
    stories: list[Headline] = parts.read(
        "news",
        lambda: headlines(
            [n for n in news if n.published_at <= now],  # a source's clock can run ahead
            limit=settings.max_headlines,
            per_ticker=settings.headlines_per_ticker,
        ),
        [],
    )
    movers = _movers(lake, store, picked, set(held), classes, parts)
    if "prices" in parts.unread:  # the charts are drawn from the same read
        parts.unread.add("indices")
        unpriced = []
    else:
        unpriced = [t for t in followed if t not in recent]
    missing = _missing(lake, parts, priced=bool(recent) or not followed, drawn=bool(lines))
    return TodayMarketsView(
        read_at=now,
        held=len(held),
        watched=len(watched),
        movers=movers,
        quiet=len(recent) - len(picked),
        unpriced=unpriced[:MAX_UNPRICED],
        unpriced_count=len(unpriced),
        exchanges=exchanges,
        follows_exchanges=uses,
        indices=lines,
        headlines=stories,
        headlines_about="followed" if followed else "market",
        missing=missing,
        unread=[kind for kind in _KINDS if kind in parts.unread],
    )


_NO_CLOSES = pd.DataFrame(columns=["ticker", "date", "close", "volume"])


def _closes(lake: Any, tickers: list[str], settings: TodaySettings, now: datetime) -> pd.DataFrame:
    """The closes behind the moves and the charts, in one scan."""
    sessions = max(settings.index_sessions, settings.usual_days + 2)
    # five sessions a week, and a few days for holidays
    start = now.date() - timedelta(days=sessions * 7 // 5 + 14)
    return read_closes(lake, list(dict.fromkeys(tickers)), start, now.date())


def _picked(
    recent: dict[str, Move], held: list[str], watched: list[str], settings: TodaySettings
) -> list[Move]:
    """The moves that stand out: of what is held first, then of what is watched."""

    def first(tickers: list[str], limit: int) -> list[Move]:
        found = [recent[t] for t in tickers if t in recent]
        return sorted(found, key=unusualness, reverse=True)[:limit]

    return first(held, settings.max_held) + first(watched, settings.max_watched)


def _movers(
    lake: Any,
    store: CalendarStore,
    picked: list[Move],
    held: set[str],
    classes: dict[str, str],
    parts: _Parts,
) -> list[Mover]:
    """``picked`` with names and the dated facts between their two closes."""
    if not picked:
        return []
    tickers = [m.ticker for m in picked]
    start, end = min(m.previous_day for m in picked), max(m.day for m in picked)
    facts = _part(lambda: _facts(lake, tickers), {})
    earnings: list[EarningsEvent] = parts.read(
        "calendars", lambda: store.earnings(start, end, tickers=tickers), []
    )
    dividends: list[DividendEvent] = parts.read(
        "calendars", lambda: store.dividends(start, end, tickers=tickers), []
    )
    filings: list[FilingEvent] = parts.read(
        "calendars", lambda: store.filings(start, end, tickers=tickers), []
    )
    windows = {
        m.ticker: move_window(
            m, _part(lambda t=m.ticker: calendar_for_ticker(t, classes.get(t)), None)
        )
        for m in picked
    }
    news: list[NewsItem] = parts.read(
        "news", lambda: store.news_in(windows, per_ticker=NEWS_PER_MOVE), []
    )

    def reasons(move: Move, after: datetime, until: datetime) -> list[MoveReason]:
        return move_reasons(
            move,
            after=after,
            until=until,
            earnings=[e for e in earnings if e.ticker == move.ticker],
            dividends=[d for d in dividends if d.ticker == move.ticker],
            filings=[f for f in filings if f.ticker == move.ticker],
            news=[n for n in news if n.ticker == move.ticker],
        )

    out = []
    for move in picked:
        after, until = windows[move.ticker]
        name, currency = facts.get(move.ticker, (None, None))
        out.append(
            Mover(
                ticker=move.ticker,
                name=name,
                held=move.ticker in held,
                last=move.last,
                currency=currency,
                change_pct=move.change,
                usual_pct=move.usual,
                previous_day=move.previous_day,
                day=move.day,
                reasons=parts.read(
                    "calendars", lambda m=move, a=after, u=until: reasons(m, a, u), []
                ),
            )
        )
    return out


def _facts(lake: Any, tickers: list[str]) -> dict[str, tuple[str | None, str | None]]:
    """Name and currency per ticker, as the lake knows them."""
    rows = lake.sql("SELECT id, name, currency FROM instruments WHERE id = ANY(?)", [tickers])
    return {
        str(r["id"]): (_text(r["name"]), _text(r["currency"]))
        for r in rows.to_dict(orient="records")
    }


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _missing(lake: Any, parts: _Parts, *, priced: bool, drawn: bool) -> list[MissingKind]:
    """The kinds of data the lake holds nothing of. One that could not be read
    is not among them."""

    def stored(kind: MissingKind, *tables: str) -> bool:
        return any(parts.read(kind, lambda t=t: _has_rows(lake, t), False) for t in tables)

    there: dict[MissingKind, bool] = {
        "prices": priced,
        "calendars": stored("calendars", "earnings_calendar", "dividend_calendar"),
        "news": stored("news", "news"),
        "indices": drawn,
    }
    return [kind for kind in _KINDS if not there[kind] and kind not in parts.unread]


def _has_rows(lake: Any, table: str) -> bool:
    return bool(len(lake.sql(f"SELECT 1 AS x FROM {table} LIMIT 1")))


def _instruments(tickers: list[str]) -> list[str]:
    """``tickers`` with an option contract counted as its underlying: the
    news and the move people care about are the stock's."""
    out = []
    for ticker in tickers:
        try:
            out.append(parse_contract_id(ticker).underlying)
        except ValueError:
            out.append(ticker)
    return list(dict.fromkeys(out))


class _Parts:
    """Reads each part on its own and keeps which kinds of data broke."""

    def __init__(self) -> None:
        self.unread: set[MissingKind] = set()

    def read[T](self, kind: MissingKind, read: Callable[[], T], default: T) -> T:
        try:
            return read()
        except duckdb.CatalogException:  # an older lake without the table holds none of it
            return default
        except Exception as exc:
            _log.warning("today.part_failed", part=kind, error_type=type(exc).__name__)
            self.unread.add(kind)
            return default


def _part[T](read: Callable[[], T], default: T) -> T:
    try:
        return read()
    except Exception as exc:
        _log.warning("today.part_failed", error_type=type(exc).__name__)
        return default
