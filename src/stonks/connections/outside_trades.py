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

A holdings export (a DEGIRO Portfolio file) says what the book held at the
end of its day. Shares it lists that no earlier trade of the book explains
are an opening holding (:func:`opening_holdings`): the books open them on
that day, with the export's price as a mark and an unknown cost. Their
ids are :data:`HOLDING_ID_BASE` plus the line's row number.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any, Literal

from stonks.connections.activity_match import CSV_PROVIDER, matched_import_ids
from stonks.fx.rates import normalize_currency

#: Added to a ``broker_activities`` id where it shares an id space with fills.
ACTIVITY_ID_BASE = 1_000_000_000_000
#: Added to a holdings export line's row number in the same id space.
HOLDING_ID_BASE = 2 * ACTIVITY_ID_BASE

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
        out.append(
            OutsideTrade(
                activity_id=activity_id,
                source="import" if r["provider"] == CSV_PROVIDER else "broker",
                symbol=str(symbol),
                ticker=r["ticker"],
                side=side,
                quantity=abs(qty),
                price=float(r["price"]),
                fee=abs(float(r["fee"] or 0.0)),
                currency=str(r["currency"]).upper() if r["currency"] else None,
                traded_at=_traded_at(r["trade_date"]),
            )
        )
    return out


@dataclass(frozen=True)
class OpeningHolding:
    """Shares the latest holdings export lists, beyond what the book's
    trades up to its day add up to. What they cost is unknown."""

    line_id: int
    #: The mapped ticker, else the export's raw symbol (an ISIN).
    symbol: str
    quantity: float
    #: The export's price per share in ``currency`` (major unit), or none.
    price: float | None
    currency: str | None
    as_of: date

    @property
    def ledger_id(self) -> int:
        return HOLDING_ID_BASE + self.line_id

    @property
    def opened_at(self) -> datetime:
        """The end of the export's day: after that day's trades, before
        any later one."""
        return datetime.combine(self.as_of, time.max, UTC)


def opening_holdings(
    state: Any, portfolio_id: str, outside: list[OutsideTrade] | None = None
) -> list[OpeningHolding]:
    """The long holdings of the portfolio's latest holdings export (not
    undone) that its own fills and outside trades up to the export's day do
    not explain, one per symbol. A holding the trades already explain, or
    one they show more of, adds nothing."""
    base = state.sql(
        "SELECT id, as_of FROM statement_imports WHERE portfolio_id = ? AND kind = 'holdings'"
        " AND undone_at IS NULL AND as_of IS NOT NULL"
        " ORDER BY as_of DESC, created_at DESC, id DESC LIMIT 1",
        [portfolio_id],
    )
    if not base:
        return []
    as_of = date.fromisoformat(str(base[0]["as_of"])[:10])
    lines: dict[str, dict[str, Any]] = {}
    for h in state.sql(
        "SELECT rowid AS line_id, raw_symbol, ticker, quantity, price, market_value, currency"
        " FROM statement_import_holdings WHERE import_id = ? AND is_cash = 0 ORDER BY rowid",
        [base[0]["id"]],
    ):
        symbol = str(h["ticker"] or h["raw_symbol"])
        line = lines.setdefault(
            symbol, {"id": int(h["line_id"]), "qty": 0.0, "price": None, "ccy": None}
        )
        qty = float(h["quantity"] or 0.0)
        line["qty"] += qty
        price = h["price"]
        if price is None and h["market_value"] is not None and abs(qty) > 1e-9:
            price = float(h["market_value"]) / qty
        if price is not None and h["currency"]:
            major, factor = normalize_currency(str(h["currency"]))
            line["price"], line["ccy"] = float(price) * factor, major
        elif price is not None:
            line["price"] = float(price)
    if not lines:
        return []
    held: dict[str, float] = {}
    for r in state.sql(
        "SELECT f.ticker, f.quantity, o.side FROM fills f"
        " JOIN orders o ON o.client_id = f.order_client_id"
        " WHERE COALESCE(f.portfolio_id, o.portfolio_id) = ? AND substr(f.filled_at, 1, 10) <= ?",
        [portfolio_id, as_of.isoformat()],
    ):
        sign = 1.0 if r["side"] == "buy" else -1.0
        ticker = str(r["ticker"])
        held[ticker] = held.get(ticker, 0.0) + sign * float(r["quantity"])
    for t in outside if outside is not None else outside_trades(state, portfolio_id):
        if t.traded_at.date() <= as_of:
            move = t.quantity if t.side == "buy" else -t.quantity
            held[t.symbol] = held.get(t.symbol, 0.0) + move
    out: list[OpeningHolding] = []
    for symbol, line in sorted(lines.items()):
        gap = float(line["qty"]) - held.get(symbol, 0.0)
        if float(line["qty"]) <= 1e-9 or gap <= 1e-9:
            continue
        out.append(
            OpeningHolding(
                line_id=int(line["id"]),
                symbol=symbol,
                quantity=gap,
                price=line["price"],
                currency=line["ccy"],
                as_of=as_of,
            )
        )
    return out
