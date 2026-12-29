"""A portfolio's paper futures book in the state DB (REQ-LEAD-FUT-4).

One book per portfolio, with paper money of its own that is not part of the
portfolio's cash or value. :func:`open_book` starts it, :func:`load_book`
gives the :class:`~stonks.futures.paper.FuturesPaperBook` that marks, rolls
and sizes, and :func:`save_book` writes back what changed. Load and save
belong in one ``state.transaction()``, so two runs never work the same book
at once.

A roll that did not finish is kept in ``futures_roll_alerts`` until its
notice was sent (:func:`unsent_alerts`, :func:`mark_sent`).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.futures import FuturesContract
from stonks.futures.paper import FuturesPaperBook, RollAlert
from stonks.futures.roll import SessionsLeft, calendar_sessions, weekday_sessions
from stonks.futures.settings import FuturesSettings
from stonks.store.state import SqliteState

__all__ = [
    "BookRow",
    "book_row",
    "book_sessions",
    "held_symbols",
    "load_book",
    "mark_sent",
    "open_book",
    "open_books",
    "record_alert",
    "save_book",
    "unsent_alerts",
]


@dataclass(frozen=True)
class BookRow:
    portfolio_id: str
    currency: str
    start_cash: float
    cash: float
    trade_cost: float
    roll_cost: float
    last_day: date | None


def _now() -> str:
    return SYSTEM_CLOCK.now().isoformat(timespec="seconds")


def open_book(state: SqliteState, portfolio_id: str, cash: float, currency: str) -> None:
    """Start the paper futures book of ``portfolio_id`` with ``cash``."""
    if not math.isfinite(cash) or cash <= 0:
        raise ValueError("a futures book starts with a positive amount of paper money")
    with state.transaction():
        if book_row(state, portfolio_id) is not None:
            raise ValueError("this portfolio already has a paper futures book")
        now = _now()
        state.execute(
            "INSERT INTO futures_paper_books (portfolio_id, currency, start_cash, cash,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            [portfolio_id, currency.upper(), cash, cash, now, now],
        )


def book_row(state: SqliteState, portfolio_id: str) -> BookRow | None:
    rows = state.sql("SELECT * FROM futures_paper_books WHERE portfolio_id = ?", [portfolio_id])
    if not rows:
        return None
    r = rows[0]
    return BookRow(
        portfolio_id=r["portfolio_id"],
        currency=r["currency"],
        start_cash=r["start_cash"],
        cash=r["cash"],
        trade_cost=r["trade_cost"],
        roll_cost=r["roll_cost"],
        last_day=date.fromisoformat(r["last_day"]) if r["last_day"] else None,
    )


def open_books(state: SqliteState) -> list[str]:
    """The portfolios with a book, closed portfolios left out."""
    rows = state.sql(
        "SELECT b.portfolio_id FROM futures_paper_books b JOIN portfolios p"
        " ON p.id = b.portfolio_id WHERE p.status != 'archived' ORDER BY b.portfolio_id"
    )
    return [str(r["portfolio_id"]) for r in rows]


def held_symbols(state: SqliteState, portfolio_id: str) -> dict[str, int]:
    rows = state.sql(
        "SELECT symbol, quantity FROM futures_paper_positions WHERE portfolio_id = ?"
        " ORDER BY symbol",
        [portfolio_id],
    )
    return {str(r["symbol"]): int(r["quantity"]) for r in rows}


def book_sessions(contracts: Iterable[FuturesContract]) -> SessionsLeft:
    """Sessions left on the calendar of the contracts. With contracts of
    several exchanges the smallest count is used, so nothing rolls late."""
    counts = [calendar_sessions(c) for c in sorted({c.session for c in contracts if c.session})]
    if not counts:
        return weekday_sessions
    return lambda as_of, deadline: min(count(as_of, deadline) for count in counts)


def load_book(
    state: SqliteState,
    portfolio_id: str,
    contracts: Iterable[FuturesContract],
    settings: FuturesSettings | None = None,
) -> FuturesPaperBook:
    """The stored book. Every held contract must be among ``contracts``."""
    row = book_row(state, portfolio_id)
    if row is None:
        raise LookupError(f"portfolio {portfolio_id!r} has no paper futures book")
    known = {c.symbol: c for c in contracts}
    positions = state.sql(
        "SELECT symbol, quantity, last_price FROM futures_paper_positions WHERE portfolio_id = ?",
        [portfolio_id],
    )
    lost = sorted(p["symbol"] for p in positions if p["symbol"] not in known)
    if lost:
        raise LookupError(f"the terms of {', '.join(lost)} are not stored any more")
    return FuturesPaperBook(
        cash=row.cash,
        contracts=known,
        settings=settings or FuturesSettings(),
        sessions_left=book_sessions(known.values()),
        portfolio_id=portfolio_id,
        positions={p["symbol"]: int(p["quantity"]) for p in positions},
        last_price={p["symbol"]: float(p["last_price"]) for p in positions},
        trade_cost=row.trade_cost,
        roll_cost=row.roll_cost,
    )


def save_book(state: SqliteState, book: FuturesPaperBook, day: date) -> None:
    """Write back a loaded book: cash, positions, the new fills and alerts."""
    pid = book.portfolio_id
    now = _now()
    with state.transaction():
        state.execute(
            "UPDATE futures_paper_books SET cash = ?, trade_cost = ?, roll_cost = ?,"
            " last_day = ?, updated_at = ? WHERE portfolio_id = ?",
            [book.cash, book.trade_cost, book.roll_cost, day.isoformat(), now, pid],
        )
        state.execute("DELETE FROM futures_paper_positions WHERE portfolio_id = ?", [pid])
        for symbol, qty in sorted(book.positions.items()):
            if qty:
                state.execute(
                    "INSERT INTO futures_paper_positions (portfolio_id, symbol, quantity,"
                    " last_price) VALUES (?, ?, ?, ?)",
                    [pid, symbol, qty, book.last_price[symbol]],
                )
        for f in book.fills:
            state.execute(
                "INSERT INTO futures_paper_fills (portfolio_id, day, symbol, quantity, price,"
                " cost, kind, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [pid, f.day.isoformat(), f.symbol, f.quantity, f.price, f.cost, f.kind, now],
            )
        for alert in book.alerts:
            record_alert(state, alert)


def record_alert(state: SqliteState, alert: RollAlert) -> None:
    """Keep ``alert`` until it is sent, once per portfolio, day and contract."""
    state.execute(
        "INSERT OR IGNORE INTO futures_roll_alerts (portfolio_id, day, symbol, detail,"
        " created_at) VALUES (?, ?, ?, ?, ?)",
        [alert.portfolio_id, alert.day.isoformat(), alert.symbol, alert.text, _now()],
    )


def _alert(row: Any) -> RollAlert:
    return RollAlert(
        date.fromisoformat(row["day"]), row["symbol"], row["detail"], row["portfolio_id"]
    )


def unsent_alerts(state: SqliteState) -> list[RollAlert]:
    rows = state.sql(
        "SELECT * FROM futures_roll_alerts WHERE sent_at IS NULL ORDER BY day, portfolio_id, symbol"
    )
    return [_alert(r) for r in rows]


def mark_sent(state: SqliteState, alert: RollAlert) -> None:
    state.execute(
        "UPDATE futures_roll_alerts SET sent_at = ? WHERE portfolio_id = ? AND day = ?"
        " AND symbol = ?",
        [_now(), alert.portfolio_id, alert.day.isoformat(), alert.symbol],
    )
