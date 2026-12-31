"""Trades from outside Stonks: what a broker sync or a CSV statement import
brought into a portfolio (REQ-BOOKS-JRN-14).

The books that pair trades (the journal, tax lots, the behaviour report)
read these beside Stonks' own fills. Two rules keep a trade from counting
twice:

- A CSV row that a broker sync of the same portfolio also brought is left
  out, the synced copy counts (:func:`matched_import_ids`).
- A row that a Stonks fill of the book already holds (same instrument,
  side, quantity and day) is left out. One fill explains one row, so a
  second identical trade on that day still counts. An order filled in parts
  may be one row at the broker and several fills here, or the other way
  round, so a day whose fills and rows add up to the same quantity is left
  out whole, and so is one row that equals all the fills left that day.

Ids. An activity's row id lives in another table than a fill's, so the two
can be equal. Readers that put both in one id space add
:data:`ACTIVITY_ID_BASE` to the activity id. Fill ids never reach it, and
both tables use AUTOINCREMENT, so an id is never given to another trade
(REQ-BOOKS-JRN-23).

A holdings export (a DEGIRO Portfolio file) says what the book held at the
end of its day. Shares it proves were held that no trade of the book
explains are an opening holding (:func:`opening_holdings`), with a mark
price and an unknown cost. Their ids are :data:`HOLDING_ID_BASE` plus a
number made from the portfolio, the day and the symbol, so the same export
imported again gives the same trade back, and no other trade its id.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from stonks.connections.activity_match import CSV_PROVIDER, matched_import_ids
from stonks.core.options import is_option_id
from stonks.fx.units import major_unit
from stonks.production.live.practice import own_fills
from stonks.store.fills import AS_TRADED

#: Added to a ``broker_activities`` id where it shares an id space with fills.
ACTIVITY_ID_BASE = 1_000_000_000_000
#: Where the ids of opening holdings start in the same id space, and how
#: many there are (all below 2**53, so a browser reads them exactly).
HOLDING_ID_BASE = 2 * ACTIVITY_ID_BASE
_HOLDING_IDS = 4 * 10**15

_EPS = 1e-9
#: An export rounds fractional shares: a difference of up to this share of
#: the line, and never more than this many shares, is no missing trade.
_ROUNDING = 0.001
_MAX_ROUNDING = 0.01

#: Quantities closer than this are the same.
_SAME = 1e-6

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
            f"SELECT f.ticker, {AS_TRADED}, substr(f.filled_at, 1, 10) AS day, o.side"
            " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
            f" WHERE COALESCE(f.portfolio_id, o.portfolio_id) = ?{own_fills(state, portfolio_id)}",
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
    kept: list[tuple[Any, str, Literal["buy", "sell"], float]] = []
    for r in rows:
        qty = float(r["quantity"])
        symbol = r["ticker"] or r["raw_symbol"]
        if int(r["id"]) in doubled or abs(qty) <= 1e-9 or not symbol:
            continue
        kept.append((r, str(symbol), "buy" if qty > 0 else "sell", qty))
    reported: defaultdict[tuple[str, str, str], float] = defaultdict(float)
    filled: defaultdict[tuple[str, str, str], float] = defaultdict(float)
    for r, symbol, side, qty in kept:
        reported[(symbol, side, str(r["trade_date"])[:10])] += abs(qty)
    for (ticker, side, quantity, day), n in own.items():
        filled[(ticker, side, day)] += quantity * n
    #: What Stonks filled that day that no row explains yet.
    left = filled.copy()
    out: list[OutsideTrade] = []
    for r, symbol, side, qty in kept:
        activity_id = int(r["id"])
        day = str(r["trade_date"])[:10]
        mine = (symbol, side, day)
        if filled[mine] > 0 and abs(filled[mine] - reported[mine]) < _SAME:
            continue
        key = _key(symbol, side, qty, day)
        if own[key] > 0:
            own[key] -= 1
            left[mine] -= abs(qty)
            continue
        if left[mine] > _SAME and abs(left[mine] - abs(qty)) < _SAME:
            left[mine] = 0.0
            continue
        currency, factor = major_unit(r["currency"])
        out.append(
            OutsideTrade(
                activity_id=activity_id,
                source="import" if r["provider"] == CSV_PROVIDER else "broker",
                symbol=symbol,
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


@dataclass(frozen=True)
class OpeningHolding:
    """Shares a holdings export proves were held, beyond what the book's
    trades add up to. What they cost is unknown."""

    ledger_id: int
    #: The mapped ticker, else the export's raw symbol (an ISIN).
    symbol: str
    quantity: float
    #: A price per share in ``currency`` (major unit) to count the journal's
    #: P&L from, or none. It is not what the shares cost.
    price: float | None
    currency: str | None
    #: The shares are held from the end of this day.
    as_of: date

    @property
    def opened_at(self) -> datetime:
        """The end of the day: after its trades, before any later one."""
        return datetime.combine(self.as_of, time.max, UTC)


@dataclass
class _Line:
    """What one export says about one symbol, its lines added up."""

    symbol: str
    quantity: float = 0.0
    price: float | None = None
    currency: str | None = None


@dataclass(frozen=True)
class _Traded:
    """The name and price a trade was made under."""

    symbol: str
    price: float
    currency: str | None


@dataclass
class _Moves:
    """One instrument's trades as signed quantities, and its splits."""

    #: ``(day, signed quantity, trade)``, oldest first.
    trades: list[tuple[date, float, _Traded]] = field(default_factory=list)
    splits: list[tuple[date, float]] = field(default_factory=list)

    def factor(self, day: date, until: date) -> float:
        """Shares of ``until`` per share of ``day``: the splits between."""
        out = 1.0
        for ex_date, ratio in self.splits:
            if day < ex_date <= until:
                out *= ratio
        return out


def opening_holdings(
    state: Any,
    portfolio_id: str,
    outside: list[OutsideTrade] | None = None,
) -> list[OpeningHolding]:
    """The holdings the portfolio's holdings exports (not undone) prove that
    its own fills and outside trades do not explain, by instrument then day.

    Each export is read in turn, oldest first. What it lists beyond the
    trades and the openings so far is held from the end of its day. When the
    trades sold shares before that day that the book never had, those were
    held too: they open on the day before that sale, at its price, so the
    sale closes them on its own day. What a later export no longer lists
    left the book without an imported trade, so it leaves the openings.
    A holding the trades explain adds nothing."""
    name = _instrument_names(state, portfolio_id)
    days = _export_days(state, portfolio_id, name)
    if not days:
        return []
    trades = outside if outside is not None else outside_trades(state, portfolio_id)
    moves = _moves(state, portfolio_id, trades, name)
    openings: dict[str, list[OpeningHolding]] = {}
    for day in sorted(days):
        lines = days[day]
        for key in sorted({*lines, *moves, *openings}):
            openings[key] = _reconcile(
                f"{portfolio_id}|{key}",
                day,
                lines.get(key),
                moves.get(key) or _Moves(),
                openings.get(key, []),
            )
    return [o for key in sorted(openings) for o in openings[key]]


def _reconcile(
    key: str, day: date, line: _Line | None, moves: _Moves, found: list[OpeningHolding]
) -> list[OpeningHolding]:
    """One instrument's openings once the export of ``day`` is read.
    Quantities are compared in that day's shares."""
    events: list[tuple[date, float, _Traded | None]] = [
        *((o.as_of, o.quantity * moves.factor(o.as_of, day), None) for o in found),
        *((d, q * moves.factor(d, day), t) for d, q, t in moves.trades if d <= day),
    ]
    listed = line.quantity if line is not None else 0.0
    gap = listed - sum(q for _, q, _ in events)
    if abs(gap) <= min(abs(listed) * _ROUNDING, _MAX_ROUNDING):
        return found
    if gap < -_EPS:
        return _give_up(found, -gap, lambda o: moves.factor(o.as_of, day))
    if gap <= _EPS:
        return found
    by_day = {o.as_of: o for o in found}

    def add(opened: date, quantity: float, at: _Traded | _Line) -> None:
        quantity /= moves.factor(opened, day)
        if (same := by_day.get(opened)) is not None:
            by_day[opened] = replace(same, quantity=same.quantity + quantity)
            return
        by_day[opened] = OpeningHolding(
            ledger_id=_holding_ledger_id(key, opened),
            symbol=at.symbol,
            quantity=quantity,
            price=at.price,
            currency=at.currency,
            as_of=opened,
        )

    # the book sold shares it never had: they were held before that sale
    # (a written option is a real short: its contracts were never held)
    balance = lowest = 0.0
    first_sale: tuple[date, _Traded] | None = None
    for event_day in sorted({d for d, _, _ in events}):
        today = [(q, t) for d, q, t in events if d == event_day]
        balance += sum(q for q, _ in today)
        if balance < lowest - _EPS:
            lowest = balance
            if first_sale is None:
                sale = next(t for q, t in today if q < 0 and t is not None)
                first_sale = (event_day, sale)
    if first_sale is not None and not is_option_id(first_sale[1].symbol):
        sold = min(-lowest, gap)
        add(first_sale[0] - timedelta(days=1), sold, first_sale[1])
        gap -= sold
    if gap > _EPS and line is not None:
        traded = [t.symbol for _, _, t in moves.trades]
        # the export may name another listing than the one the book trades
        if traded and line.symbol not in traded:
            line = replace(line, symbol=traded[-1])
        add(day, gap, line)
    return [by_day[opened] for opened in sorted(by_day)]


def _give_up(
    found: list[OpeningHolding], quantity: float, factor: Callable[[OpeningHolding], float]
) -> list[OpeningHolding]:
    """``found`` less ``quantity`` shares, the newest opening first."""
    out: list[OpeningHolding] = []
    for o in reversed(found):
        held = o.quantity * factor(o)
        gone = min(held, quantity)
        quantity -= gone
        if held - gone > _EPS:
            out.append(replace(o, quantity=(held - gone) / factor(o)))
    return out[::-1]


def _holding_ledger_id(key: str, day: date) -> int:
    digest = hashlib.sha256(f"{key}|{day.isoformat()}".encode()).digest()
    return HOLDING_ID_BASE + int.from_bytes(digest[:8], "big") % _HOLDING_IDS


def _instrument_names(state: Any, portfolio_id: str) -> Callable[[str], str]:
    """One name per instrument for the tickers and raw symbols of the
    book's imported rows. A broker may trade one ISIN under two listings,
    and one ticker may get a new ISIN, so names that share a row are one
    instrument, called by its first raw symbol. A symbol mapped to a ticker
    later keeps its name."""
    group: dict[str, set[str]] = {}
    raws: set[str] = set()
    for r in state.sql(
        "SELECT raw_symbol, ticker FROM broker_activities WHERE portfolio_id = ?"
        " AND kind = 'trade' AND raw_symbol IS NOT NULL AND ticker IS NOT NULL"
        " UNION SELECT h.raw_symbol, h.ticker FROM statement_import_holdings h"
        " JOIN statement_imports i ON i.id = h.import_id"
        " WHERE i.portfolio_id = ? AND h.is_cash = 0 AND h.ticker IS NOT NULL",
        [portfolio_id, portfolio_id],
    ):
        raw, ticker = str(r["raw_symbol"]), str(r["ticker"])
        raws.add(raw)
        joined = group.get(raw, {raw}) | group.get(ticker, {ticker})
        for member in joined:
            group[member] = joined

    def name(symbol: str) -> str:
        return min(group.get(symbol, {symbol}) & raws, default=symbol)

    return name


def _export_days(
    state: Any, portfolio_id: str, name: Callable[[str], str]
) -> dict[date, dict[str, _Line]]:
    """What the exports of each day list, by instrument. A second file of
    one day keeps only its new lines, so its lines replace the first's
    instrument by instrument."""
    out: dict[date, dict[str, _Line]] = {}
    for export in state.sql(
        "SELECT id, as_of FROM statement_imports WHERE portfolio_id = ? AND kind = 'holdings'"
        " AND undone_at IS NULL AND as_of IS NOT NULL ORDER BY as_of, created_at, id",
        [portfolio_id],
    ):
        lines: dict[str, _Line] = {}
        for h in state.sql(
            "SELECT raw_symbol, ticker, quantity, price, market_value, currency"
            " FROM statement_import_holdings WHERE import_id = ? AND is_cash = 0 ORDER BY row_id",
            [export["id"]],
        ):
            raw = str(h["raw_symbol"])
            line = lines.setdefault(name(raw), _Line(str(h["ticker"] or raw)))
            quantity = float(h["quantity"] or 0.0)
            line.quantity += quantity
            price = h["price"]
            if price is None and h["market_value"] is not None and abs(quantity) > _EPS:
                price = float(h["market_value"]) / quantity
            if price is not None:
                line.currency, factor = major_unit(h["currency"])
                line.price = float(price) * factor
        out.setdefault(date.fromisoformat(str(export["as_of"])[:10]), {}).update(lines)
    return out


def _moves(
    state: Any, portfolio_id: str, trades: list[OutsideTrade], name: Callable[[str], str]
) -> dict[str, _Moves]:
    """The own fills, outside trades and splits of every instrument."""
    out: dict[str, _Moves] = {}

    def of(symbol: str) -> _Moves:
        return out.setdefault(name(symbol), _Moves())

    for f in state.sql(
        f"SELECT f.ticker, {AS_TRADED}, substr(f.filled_at, 1, 10) AS day, o.side"
        " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
        f" WHERE COALESCE(f.portfolio_id, o.portfolio_id) = ?{own_fills(state, portfolio_id)}"
        " ORDER BY f.filled_at, f.id",
        [portfolio_id],
    ):
        sign = 1.0 if f["side"] == "buy" else -1.0
        made = _Traded(str(f["ticker"]), float(f["price"]), None)
        day = date.fromisoformat(str(f["day"]))
        of(made.symbol).trades.append((day, sign * float(f["quantity"]), made))
    for t in trades:
        sign = 1.0 if t.side == "buy" else -1.0
        made = _Traded(t.symbol, t.price, t.currency)
        of(t.symbol).trades.append((t.traded_at.date(), sign * t.quantity, made))
    splits: set[tuple[str, date, float]] = set()
    for s in state.sql(
        "SELECT ticker, ex_date, value FROM corporate_action_ledger"
        " WHERE portfolio_id = ? AND kind = 'split' AND value > 0 ORDER BY ex_date, ticker",
        [portfolio_id],
    ):
        symbol = str(s["ticker"])
        # one split, also when two listings of the instrument carry it
        split = (
            name(symbol),
            date.fromisoformat(str(s["ex_date"])[:10]),
            float(s["value"]),
        )
        if split not in splits:
            splits.add(split)
            of(symbol).splits.append(split[1:])
    return out
