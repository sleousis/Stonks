"""Which symbols the app's stream subscribes (REQ-LEAD-LIVE-2).

The vendor allows a number of symbols at once (50 on EODHD), so the most
useful come first:

1. what the key holder has open orders on (tickets that wait, orders that
   work and orders filled in the last day) and what their portfolios hold,
   then the tickers of the intraday portfolios, which trade on them,
2. their price alerts,
3. their watchlists, then ``[streaming] tickers`` from the file.

Only the key holder's lists count while the vendor's live prices are for
them alone (:mod:`stonks.streaming.access`). The host asks again every few
seconds, so a new order or alert streams within a minute.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta

from stonks.calendars.tracking import held_tickers, owned_portfolio_ids, watchlist_tickers
from stonks.core.options import is_option_id, parse_contract_id
from stonks.store.state import SqliteState
from stonks.streaming.access import key_holder

#: A filled order stays on the list this long: the day's snapshot, which
#: lists it as a holding, is only written after the close.
RECENT_ORDERS = timedelta(days=1)


def ordered_tickers(state: SqliteState, portfolio_ids: Sequence[str], now: datetime) -> list[str]:
    """Tickers of open tickets and orders, and of orders filled lately."""
    if not portfolio_ids:
        return []
    marks = ",".join("?" for _ in portfolio_ids)
    tickets = state.sql(
        f"SELECT DISTINCT ticker FROM order_tickets WHERE portfolio_id IN ({marks})"
        " AND status IN ('awaiting_approval', 'approved', 'submitted') ORDER BY ticker",
        list(portfolio_ids),
    )
    orders = state.sql(
        f"SELECT ticker, MAX(created_at) AS at FROM orders WHERE portfolio_id IN ({marks})"
        " AND (status IN ('pending', 'partially_filled') OR (status = 'filled'"
        " AND COALESCE(updated_at, created_at) >= ?)) GROUP BY ticker ORDER BY at DESC, ticker",
        [*portfolio_ids, (now - RECENT_ORDERS).isoformat()],
    )
    return [str(r["ticker"]) for r in (*tickets, *orders)]


def alert_tickers(state: SqliteState, user_id: str, today: str) -> list[str]:
    """Tickers of the person's enabled price alerts (a watchlist's alert
    counts with its watchlist)."""
    rows = state.sql(
        "SELECT DISTINCT ticker FROM price_alert_rules WHERE owner_id = ? AND enabled = 1"
        " AND target_kind = 'ticker' AND ticker IS NOT NULL"
        " AND (expires_on IS NULL OR expires_on >= ?) ORDER BY ticker",
        [user_id, today],
    )
    return [str(r["ticker"]) for r in rows]


def pick_symbols(
    state: SqliteState,
    *,
    now: datetime,
    limit: int,
    supports: Callable[[str], bool] = lambda _ticker: True,
    intraday: Iterable[str] = (),
    extra: Iterable[str] = (),
) -> list[str]:
    """The tickers to stream, most useful first, at most ``limit``. A held
    option counts as its underlying. A ticker the source cannot stream takes
    no place."""
    person = key_holder(state)
    wanted: list[str] = []
    if person is not None:
        books = owned_portfolio_ids(state, person)
        wanted += ordered_tickers(state, books, now)
        wanted += held_tickers(state, books)
    wanted += intraday
    if person is not None:
        wanted += alert_tickers(state, person, now.date().isoformat())
        wanted += watchlist_tickers(state, person)
    wanted += extra
    out: list[str] = []
    seen: set[str] = set()
    for ticker in wanted:
        name = parse_contract_id(ticker).underlying if is_option_id(ticker) else ticker
        if name in seen:
            continue
        seen.add(name)
        if supports(name):
            out.append(name)
        if len(out) >= limit:
            break
    return out
