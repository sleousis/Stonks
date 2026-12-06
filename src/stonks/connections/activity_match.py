"""Match a statement import's rows with a broker sync's (REQ-BOOKS-IMP-12).

A CSV statement and a broker connection can both bring the same trade, cash
move or dividend, each under its own id. Their **match key** is what the
activity says, not who sent it: kind, day, instrument, quantity and price
for a trade, kind, day, instrument and amount for the rest. A row whose key
a sync already holds is a duplicate when imported, and a CSV row that a
later sync also brings is left out where both would count.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from stonks.connections.base import Activity

CSV_PROVIDER = "csv"


def _symbol(ticker: str | None, raw_symbol: str | None) -> str:
    """The instrument as both sides can name it: the ticker's root (our
    ``AAPL.US`` and a broker's ``AAPL`` meet), else the raw symbol."""
    name = (ticker or raw_symbol or "").strip().upper()
    return name.split(".")[0] if ticker else name


def match_key(
    kind: str,
    trade_date: date | str | None,
    ticker: str | None,
    raw_symbol: str | None,
    quantity: float | None,
    price: float | None,
    amount: float | None,
) -> str | None:
    """The key two copies of one activity share, or ``None`` when the
    activity says too little to match safely."""
    if trade_date is None:
        return None
    day = trade_date.isoformat() if isinstance(trade_date, date) else str(trade_date)[:10]
    symbol = _symbol(ticker, raw_symbol)
    if kind == "trade":
        if quantity is None or price is None or not symbol:
            return None
        return f"match:trade:{day}:{symbol}:{float(quantity):.6g}:{float(price):.4g}"
    if amount is None:
        return None
    return f"match:{kind}:{day}:{symbol}:{float(amount):.2f}"


def activity_key(a: Activity) -> str | None:
    return match_key(a.kind, a.trade_date, a.ticker, a.raw_symbol, a.quantity, a.price, a.amount)


def row_key(r: Any) -> str | None:
    return match_key(
        r["kind"], r["trade_date"], r["ticker"], r["raw_symbol"], r["quantity"], r["price"],
        r["amount"],
    )  # fmt: skip


def synced_keys(state: Any, user_id: str) -> set[str]:
    """Match keys of every activity a broker sync brought for ``user_id``."""
    rows = state.sql(
        "SELECT a.kind, a.trade_date, a.ticker, a.raw_symbol, a.quantity, a.price, a.amount"
        " FROM broker_activities a JOIN broker_connections c ON c.id = a.connection_id"
        " WHERE c.user_id = ? AND c.provider <> ?",
        [user_id, CSV_PROVIDER],
    )
    return {k for r in rows if (k := row_key(r)) is not None}


def matched_import_ids(state: Any, portfolio_id: str) -> set[int]:
    """Ids of the portfolio's imported activities that a sync of the same
    portfolio also brought: readers count the synced copy only."""
    rows = state.sql(
        "SELECT a.id, a.kind, a.trade_date, a.ticker, a.raw_symbol, a.quantity, a.price,"
        " a.amount, c.provider FROM broker_activities a"
        " JOIN broker_connections c ON c.id = a.connection_id WHERE a.portfolio_id = ?",
        [portfolio_id],
    )
    synced = {k for r in rows if r["provider"] != CSV_PROVIDER and (k := row_key(r))}
    return {
        int(r["id"])
        for r in rows
        if r["provider"] == CSV_PROVIDER and (k := row_key(r)) is not None and k in synced
    }
