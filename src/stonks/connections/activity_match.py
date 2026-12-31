"""Match a statement import's rows with a broker sync's (REQ-BOOKS-IMP-12).

A CSV statement and a broker connection can both bring the same trade, cash
move or dividend, each under its own id. Their **match key** is what the
activity says, not who sent it: kind, day, instrument, quantity and price
for a trade, kind, day, instrument and amount for the rest. A row whose key
a sync already holds is a duplicate when imported, and a CSV row that a
later sync also brings is left out where both would count. Trades with no
such twin are compared by what a day's buys, or sells, of an instrument add
up to, because one side may list an order and the other its fills.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from stonks.connections.base import Activity

CSV_PROVIDER = "csv"

#: How far two average prices may be apart: a statement rounds its own.
_PRICE_TOLERANCE = 0.001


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


def row_key(r: _Row) -> str | None:
    return match_key(r.kind, r.trade_date, r.ticker, r.raw_symbol, r.quantity, r.price, r.amount)


@dataclass(frozen=True)
class _Row:
    """What a match reads of one activity, stored or about to be."""

    ref: str
    kind: str
    trade_date: date | str | None
    ticker: str | None
    raw_symbol: str | None
    quantity: float | None
    price: float | None
    amount: float | None

    @classmethod
    def of(cls, ref: object, r: Any) -> _Row:
        return cls(str(ref), r["kind"], r["trade_date"], r["ticker"], r["raw_symbol"],
                   r["quantity"], r["price"], r["amount"])  # fmt: skip

    @property
    def side(self) -> tuple[str, str, bool] | None:
        """Day, instrument and side of a trade."""
        symbol = _symbol(self.ticker, self.raw_symbol)
        if self.kind != "trade" or self.trade_date is None or not symbol:
            return None
        if not self.quantity or self.price is None:
            return None
        return str(self.trade_date)[:10], symbol, self.quantity > 0


def _brought_twice(imported: Sequence[_Row], synced: Sequence[_Row]) -> set[str]:
    """The ``ref`` of each imported row that ``synced``, one portfolio's
    rows, also holds: row by row, and then per day, instrument and side. An
    order that filled in parts is one row in a statement and one per fill
    from a broker (or the other way round), so what is left over on both
    sides matches when it adds up to the same quantity at the same price."""
    there = Counter(k for r in synced if (k := row_key(r)) is not None)
    out: set[str] = set()
    left: defaultdict[tuple[str, str, bool], list[_Row]] = defaultdict(list)
    used: Counter[str] = Counter()
    for r in imported:
        key = row_key(r)
        if key is not None and key in there:
            out.add(r.ref)
            used[key] += 1
        elif r.side is not None:
            left[r.side].append(r)
    if not left:
        return out
    parts: defaultdict[tuple[str, str, bool], list[_Row]] = defaultdict(list)
    for r in synced:
        key = row_key(r)
        if key is not None and used[key] > 0:
            used[key] -= 1  # explained by its own imported copy
        elif r.side is not None:
            parts[r.side].append(r)
    for side, rows in left.items():
        if side in parts and _same_total(rows, parts[side]):
            out |= {r.ref for r in rows}
    return out


def _same_total(a: Sequence[_Row], b: Sequence[_Row]) -> bool:
    (units_a, price_a), (units_b, price_b) = _total(a), _total(b)
    return math.isclose(units_a, units_b, rel_tol=1e-6, abs_tol=1e-6) and math.isclose(
        price_a, price_b, rel_tol=_PRICE_TOLERANCE, abs_tol=1e-6
    )


def _total(rows: Sequence[_Row]) -> tuple[float, float]:
    """Units, and the average price paid for one."""
    units = sum(abs(r.quantity or 0.0) for r in rows)
    return units, sum(abs(r.quantity or 0.0) * (r.price or 0.0) for r in rows) / units


def already_synced(state: Any, user_id: str, activities: Iterable[Activity]) -> set[str]:
    """The ``provider_activity_id`` of each of ``activities``, a statement's,
    that a broker sync already brought into one of the user's portfolios."""
    imported = [
        _Row(a.provider_activity_id, a.kind, a.trade_date, a.ticker, a.raw_symbol, a.quantity,
             a.price, a.amount)
        for a in activities
    ]  # fmt: skip
    by_portfolio: defaultdict[str | None, list[_Row]] = defaultdict(list)
    for r in state.sql(
        "SELECT a.id, a.portfolio_id, a.kind, a.trade_date, a.ticker, a.raw_symbol, a.quantity,"
        " a.price, a.amount FROM broker_activities a"
        " JOIN broker_connections c ON c.id = a.connection_id"
        " WHERE c.user_id = ? AND c.provider <> ?",
        [user_id, CSV_PROVIDER],
    ):
        by_portfolio[r["portfolio_id"]].append(_Row.of(r["id"], r))
    out: set[str] = set()
    for rows in by_portfolio.values():
        out |= _brought_twice(imported, rows)
    return out


def matched_import_ids(state: Any, portfolio_id: str) -> set[int]:
    """Ids of the portfolio's imported activities that a sync of the same
    portfolio also brought: readers count the synced copy only."""
    imported: list[_Row] = []
    synced: list[_Row] = []
    for r in state.sql(
        "SELECT a.id, a.kind, a.trade_date, a.ticker, a.raw_symbol, a.quantity, a.price,"
        " a.amount, c.provider FROM broker_activities a"
        " JOIN broker_connections c ON c.id = a.connection_id WHERE a.portfolio_id = ?",
        [portfolio_id],
    ):
        (imported if r["provider"] == CSV_PROVIDER else synced).append(_Row.of(r["id"], r))
    return {int(ref) for ref in _brought_twice(imported, synced)}
