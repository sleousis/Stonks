"""Trades from outside Stonks: what a broker sync or a CSV statement import
brought into a portfolio (REQ-BOOKS-JRN-14).

The books that pair trades (the journal, tax lots, the behaviour report)
read these beside Stonks' own fills. Two rules keep a trade from counting
twice:

- A CSV row that a broker sync of the same portfolio also brought is left
  out, the synced copy counts (:func:`matched_import_ids`).
- A row that a Stonks fill of the book already holds (same instrument,
  side, quantity and day) is left out. One fill explains one row, so a
  second identical trade on that day still counts.

Ids. An activity's row id lives in another table than a fill's, so the two
can be equal. Readers that put both in one id space add
:data:`ACTIVITY_ID_BASE` to the activity id. Fill ids never reach it, and
both tables use AUTOINCREMENT, so an id is never given to another trade
(REQ-BOOKS-JRN-23).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from stonks.connections.activity_match import CSV_PROVIDER, matched_import_ids
from stonks.fx.units import major_unit

#: Added to a ``broker_activities`` id where it shares an id space with fills.
ACTIVITY_ID_BASE = 1_000_000_000_000

OutsideSource = Literal["broker", "import"]


@dataclass(frozen=True)
class OutsideTrade:
    activity_id: int
    #: ``import`` for a CSV statement, ``broker`` for a broker sync.
    source: OutsideSource
    #: The mapped ticker, else the broker's raw symbol (an ISIN).
    symbol: str
    ticker: str | None
    side: Literal["buy", "sell"]
    quantity: float
    #: Price and fee are in ``currency``, always a major unit: a row priced
    #: in pence is in pounds here, like Stonks' own fills.
    price: float
    fee: float
    currency: str | None
    traded_at: datetime

    @property
    def ledger_id(self) -> int:
        """The id in the space shared with fills."""
        return ACTIVITY_ID_BASE + self.activity_id


def _key(ticker: str, side: str, quantity: float, day: str) -> tuple[str, str, float, str]:
    return (ticker, side, round(abs(quantity), 6), day)


def _traded_at(value: Any) -> datetime:
    """The trade time: a bare day is midnight UTC, naive times are UTC."""
    ts = datetime.fromisoformat(str(value))
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)


def outside_trades(state: Any, portfolio_id: str) -> list[OutsideTrade]:
    """The portfolio's synced and imported trades that no Stonks fill of
    the book already holds, oldest first."""
    own = Counter(
        _key(r["ticker"], r["side"], float(r["quantity"]), str(r["day"]))
        for r in state.sql(
            "SELECT f.ticker, f.quantity, substr(f.filled_at, 1, 10) AS day, o.side"
            " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
            " WHERE COALESCE(f.portfolio_id, o.portfolio_id) = ?",
            [portfolio_id],
        )
    )
    doubled = matched_import_ids(state, portfolio_id)
    rows = state.sql(
        "SELECT a.id, a.ticker, a.raw_symbol, a.quantity, a.price, a.fee, a.currency,"
        " a.trade_date, c.provider FROM broker_activities a"
        " JOIN broker_connections c ON c.id = a.connection_id"
        " WHERE a.portfolio_id = ? AND a.kind = 'trade' AND a.trade_date IS NOT NULL"
        " AND a.quantity IS NOT NULL AND a.price IS NOT NULL"
        " ORDER BY a.trade_date, a.id",
        [portfolio_id],
    )
    out: list[OutsideTrade] = []
    for r in rows:
        activity_id = int(r["id"])
        qty = float(r["quantity"])
        symbol = r["ticker"] or r["raw_symbol"]
        if activity_id in doubled or abs(qty) <= 1e-9 or not symbol:
            continue
        side: Literal["buy", "sell"] = "buy" if qty > 0 else "sell"
        key = _key(str(symbol), side, qty, str(r["trade_date"])[:10])
        if own[key] > 0:
            own[key] -= 1
            continue
        currency, factor = major_unit(r["currency"])
        out.append(
            OutsideTrade(
                activity_id=activity_id,
                source="import" if r["provider"] == CSV_PROVIDER else "broker",
                symbol=str(symbol),
                ticker=r["ticker"],
                side=side,
                quantity=abs(qty),
                price=float(r["price"]) * factor,
                fee=abs(float(r["fee"] or 0.0)) * factor,
                currency=currency,
                traded_at=_traded_at(r["trade_date"]),
            )
        )
    return out
