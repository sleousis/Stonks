"""What our data is holding back, and for which portfolios (REQ-DATA-FRESH-8).

Three things stop an order because of data, not because of a strategy:

- the global ``operational`` halt, opened on stale prices or when the
  vendor's prices disagree with a second source;
- the tick, which leaves out a buy with no fresh price;
- the day's price check, which holds new buys of a ticker that gaps.

:class:`DataHoldsService` puts them in one answer: the tickers, the reason
in plain words, and each portfolio with PAPER or LIVE. It also says which
tickers the reader's portfolios hold, so the Data page can mark the series
real money depends on. Everyone sees their own portfolios only, an admin
too. Reading only: nothing here opens or clears a halt.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.accounts import PortfolioRepository
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID, Portfolio
from stonks.app.context import AppContext
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.interval import Interval
from stonks.logging import get_logger
from stonks.production.halts import Halt, halts_enabled, list_halts
from stonks.production.live.stamp import BookStamps
from stonks.production.price_check import held_by_portfolio, latest_check
from stonks.production.price_loss import VENDOR_ACTOR
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.data_holds")

HoldReason = Literal[
    "stale_price", "price_gap", "quarantine", "not_trading", "backup_source", "source_gone"
]

#: A bar set aside this many days before the trading run explains a price
#: that is not fresh.
QUARANTINE_LOOKBACK_DAYS = 14

_FRESHNESS = re.compile(r"freshness:([^,\s]+)")
_MORE = re.compile(r" and (\d+) more$")


class HoldBook(BaseModel):
    """One of the reader's portfolios, PAPER or LIVE."""

    portfolio_id: str
    portfolio_name: str
    live: bool = Field(description="The book trades real money (LIVE). False: PAPER.")


class DataHaltView(BaseModel):
    """The open operational halt, when stale or disputed prices opened it."""

    halt_id: int
    since: str
    reason: HoldReason
    #: The tickers behind it. Empty when the halt does not name any.
    tickers: list[str]
    #: Failing checks past the ones the halt names.
    more: int = 0
    #: The reader's portfolios it covers: all of them, or the real-money ones
    #: when only their price source is gone.
    books: list[HoldBook]


class HeldOrderView(BaseModel):
    """New buys of ``ticker`` our data held back."""

    ticker: str
    reason: HoldReason
    #: One plain sentence.
    detail: str
    as_of: date | None
    books: list[HoldBook]


class HeldTickerView(BaseModel):
    """A ticker the reader's portfolios hold."""

    ticker: str
    live: bool = Field(description="At least one of the portfolios trades real money.")
    books: list[HoldBook]


class DataHoldsView(BaseModel):
    halt: DataHaltView | None = None
    held_orders: list[HeldOrderView] = []
    held_tickers: list[HeldTickerView] = []


_DETAIL: Mapping[HoldReason, str] = {
    "stale_price": "No fresh price was stored, so new buys were left out. Sells still go out.",
    "price_gap": "Two price sources disagree, so new buys wait. Sells still go out.",
    "quarantine": (
        "The newest prices failed the checks and were set aside, so new buys were left out."
        " Sells still go out."
    ),
    "not_trading": "It no longer trades, so new buys were left out.",
    "backup_source": (
        "The newest price came from a backup source, so new real-money buys wait."
        " Sells still go out."
    ),
    "source_gone": (
        "Our price source gave no new prices, so new real-money buys wait. Sells still go out."
    ),
}


class DataHoldsService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def view(self, principal: Principal) -> DataHoldsView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            mine = {p.id: p for p in PortfolioRepository(state).list(principal.scope)}
            stamps = BookStamps(state, self._ctx.settings)
            books = {pid: _book(p, stamps) for pid, p in mine.items()}
            holdings = {
                pid: tickers for pid, tickers in held_by_portfolio(state).items() if pid in books
            }
            check = latest_check(state)
            tick_day, dropped, gone, backup = _dropped_buys(state, set(books))
            halt = _data_halt(state, check, books)
        gaps = self._gaps(check, tick_day)
        orders = self._orders(books, holdings, tick_day, dropped, gone, backup, gaps, check)
        return DataHoldsView(
            halt=halt, held_orders=orders, held_tickers=_held_tickers(books, holdings)
        )

    @staticmethod
    def _gaps(check: dict[str, Any] | None, tick_day: date | None) -> set[str]:
        """Tickers the newest price check holds, unless a later trading run
        has been and gone."""
        if check is None:
            return set()
        day = date.fromisoformat(str(check["as_of"]))
        return set(check["held"]) if tick_day is None or day >= tick_day else set()

    def _orders(
        self,
        books: Mapping[str, HoldBook],
        holdings: Mapping[str, list[str]],
        tick_day: date | None,
        dropped: Mapping[str, set[str]],
        gone: set[str],
        backup: set[str],
        gaps: set[str],
        check: dict[str, Any] | None,
    ) -> list[HeldOrderView]:
        by_ticker: dict[str, set[str]] = {t: set(pids) for t, pids in dropped.items()}
        for pid, tickers in holdings.items():  # a gap also holds buys still to come
            for ticker in tickers:
                if ticker in gaps:
                    by_ticker.setdefault(ticker, set()).add(pid)
        stale = sorted(t for t in by_ticker if t not in gaps | gone | backup)
        aside = self._set_aside(stale, tick_day)
        out: list[HeldOrderView] = []
        for ticker in sorted(by_ticker):
            reason: HoldReason = (
                "not_trading"
                if ticker in gone
                else "price_gap"
                if ticker in gaps
                else "backup_source"
                if ticker in backup
                else "quarantine"
                if ticker in aside
                else "stale_price"
            )
            day = date.fromisoformat(str(check["as_of"])) if check and ticker in gaps else tick_day
            out.append(
                HeldOrderView(
                    ticker=ticker,
                    reason=reason,
                    detail=_DETAIL[reason],
                    as_of=day,
                    books=_sorted(books[pid] for pid in by_ticker[ticker]),
                )
            )
        return out

    def _set_aside(self, tickers: list[str], day: date | None) -> set[str]:
        """The ``tickers`` with a daily bar set aside shortly before ``day``.
        A busy lake leaves the plainer reason, never an error."""
        if not tickers or day is None:
            return set()
        try:
            with self._ctx.lake() as lake:
                counts = lake.quarantine_counts(
                    tickers,
                    Interval.parse("1d"),
                    day - timedelta(days=QUARANTINE_LOOKBACK_DAYS),
                    day,
                )
        except Exception as exc:
            _log.warning("data_holds.quarantine_unreadable", error=str(exc))
            return set()
        return set(counts)


def _book(portfolio: Portfolio, stamps: BookStamps) -> HoldBook:
    return HoldBook(
        portfolio_id=portfolio.id, portfolio_name=portfolio.name, live=stamps.live(portfolio.id)
    )


def _sorted(books: Any) -> list[HoldBook]:
    """Real money first, then by name."""
    return sorted(books, key=lambda b: (not b.live, b.portfolio_name.lower(), b.portfolio_id))


def _held_tickers(
    books: Mapping[str, HoldBook], holdings: Mapping[str, list[str]]
) -> list[HeldTickerView]:
    by_ticker: dict[str, list[HoldBook]] = {}
    for pid, tickers in holdings.items():
        for ticker in tickers:
            by_ticker.setdefault(ticker, []).append(books[pid])
    return [
        HeldTickerView(ticker=t, live=any(b.live for b in held), books=_sorted(held))
        for t, held in sorted(by_ticker.items())
    ]


def _dropped_buys(
    state: SqliteState, mine: set[str]
) -> tuple[date | None, dict[str, set[str]], set[str], set[str]]:
    """The day of the newest finished trading run, the buys it left out for
    want of a fresh price (ticker to the reader's portfolios), those of them
    it left out because the name no longer trades, and those that had a price
    from a backup source only."""
    rows = state.sql(
        "SELECT id, started_at, summary_json FROM tick_runs WHERE status IN ('ok', 'partial')"
        " AND summary_json IS NOT NULL ORDER BY started_at DESC, rowid DESC LIMIT 20"
    )
    for row in rows:
        try:
            summary = json.loads(row["summary_json"] or "{}")
        except ValueError:
            continue
        if not isinstance(summary, dict) or summary.get("dry_run"):
            continue
        found = re.match(r"^tick_(\d{4}-\d{2}-\d{2})_", str(row["id"]))
        day = date.fromisoformat(found[1] if found else str(row["started_at"])[:10])
        per_book = summary.get("portfolios")
        if not isinstance(per_book, dict):
            per_book = {summary.get("portfolio_id", DEFAULT_PORTFOLIO_ID): summary}
        dropped: dict[str, set[str]] = {}
        gone: set[str] = set()
        backup: set[str] = set()
        for pid, book in per_book.items():
            if pid not in mine or not isinstance(book, dict):
                continue
            for ticker in book.get("stale_buys_dropped") or []:
                dropped.setdefault(str(ticker), set()).add(pid)
            gone.update(str(t) for t in book.get("not_trading_dropped") or [])
            backup.update(str(t) for t in book.get("fallback_buys_dropped") or [])
        return day, dropped, gone, backup
    return None, {}, set(), set()


def _data_halt(
    state: SqliteState, check: dict[str, Any] | None, books: Mapping[str, HoldBook]
) -> DataHaltView | None:
    """The global halt, else the one of a lost price source on the reader's
    real-money portfolios (REQ-DATA-LOSS-2)."""
    if not halts_enabled(state):
        return None
    open_halts = [h for h in list_halts(state) if h.kind == "operational"]
    halt = next((h for h in open_halts if h.scope == "global"), None)
    if halt is not None:
        return _halt_view(halt, check, list(books.values()))
    mine = [h for h in open_halts if h.tripped_by == VENDOR_ACTOR and h.portfolio_id in books]
    if not mine:
        return None
    return DataHaltView(
        halt_id=mine[0].id,
        since=min(h.tripped_at for h in mine),
        reason="source_gone",
        tickers=[],
        books=_sorted(books[str(h.portfolio_id)] for h in mine),
    )


def _halt_view(
    halt: Halt, check: dict[str, Any] | None, books: list[HoldBook]
) -> DataHaltView | None:
    """``None`` when the halt is not about prices (a stuck run)."""
    tickers = sorted(set(_FRESHNESS.findall(halt.reason)))
    reason: HoldReason = "stale_price"
    if not tickers:
        if "price_check" not in halt.reason and not halt.reason.startswith("price check:"):
            return None
        reason = "price_gap"
        tickers = sorted(check["held"]) if check is not None else []
    more = _MORE.search(halt.reason)
    return DataHaltView(
        halt_id=halt.id,
        since=halt.tripped_at,
        reason=reason,
        tickers=tickers,
        more=int(more[1]) if more else 0,
        books=_sorted(books),
    )
