"""New money a broker's API does not list (REQ-LEAD-CASH-5).

Some broker connections list no deposits. Without them, money a person put
in would read as profit. Between two syncs the account's cash can only move
by what the broker lists (trades, dividends, fees, deposits) and by the
positions it bought or sold. What is left over came from outside.

- A rise with no listed reason is an **unconfirmed inflow**: shown as "Cash
  went up, not confirmed as a deposit". The return math takes it out, so it
  is never profit, and the figures of its dates are not final.
- It is never called a deposit. Only the broker's own sync or a statement
  file from the broker turns it into one, because the listed deposit then
  explains the move.
- A small rest is nothing: prices between two syncs are not exact. The
  floor grows with the value of what was traded without being listed.
- A listed move can land a few days before or after its cash. Rests of
  opposite sign within :data:`NET_DAYS` days cancel each other.
- Positions in a currency with no rate leave their dates out: Stonks then
  does not know, and claims nothing.

CSV portfolios are left out: their snapshots are built from the listed rows.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from stonks.connections.activity_match import CSV_PROVIDER, matched_import_ids
from stonks.fx import FxRates, normalize_currency
from stonks.store.state import SqliteState

__all__ = ["CashMove", "explained", "unconfirmed_inflows", "unexplained_moves"]

#: Days within which a listed move and its cash belong together.
NET_DAYS = 5
#: The smallest rest that counts, as money and as a part of the account.
MIN_AMOUNT = 1.0
MIN_SHARE = 0.0025
#: What the price of an unlisted trade can be off by.
PRICE_NOISE = 0.02
#: What cash in other currencies can move by between two syncs.
CASH_NOISE = 0.01
#: A holding whose value stayed within this while its shares changed by more
#: than a fifth was split, not traded.
SPLIT_VALUE = 0.1
SPLIT_SHARES = 0.2


@dataclass(frozen=True)
class CashMove:
    """Money that moved between two syncs with no listed reason."""

    #: The later sync's day. The cash moved after ``since``.
    day: date
    since: date
    #: In the account's currency. Positive: in.
    amount: float
    #: How far off the amount can be.
    noise: float


@dataclass(frozen=True)
class _Held:
    quantity: float
    #: Value per share, in the account's currency (``None`` without a price).
    each: float | None


@dataclass(frozen=True)
class _Snap:
    day: date
    cash: float
    total: float
    held: Mapping[str, _Held]
    #: A position or its rate could not be read in the account's currency.
    unread: bool
    foreign: bool


def _name(ticker: str | None, raw: str | None) -> str:
    return (ticker or raw or "").strip().upper()


def unconfirmed_inflows(
    state: SqliteState,
    portfolio_id: str,
    *,
    fx_loader: Callable[[Iterable[str]], FxRates] | None = None,
) -> list[CashMove]:
    """The rises in cash the broker lists no reason for, oldest first."""
    return [m for m in unexplained_moves(state, portfolio_id, fx_loader=fx_loader) if m.amount > 0]


def unexplained_moves(
    state: SqliteState,
    portfolio_id: str,
    *,
    fx_loader: Callable[[Iterable[str]], FxRates] | None = None,
) -> list[CashMove]:
    """Every move of cash with no listed reason, in and out."""
    currency = _synced_account(state, portfolio_id)
    if currency is None:
        return []
    positions = _positions(state, portfolio_id)
    activities = _activities(state, portfolio_id)
    codes = {str(r["currency"]) for r in [*positions, *activities] if r["currency"]}
    foreign = {c for c in codes if normalize_currency(c) != normalize_currency(currency)}
    rates = fx_loader(sorted(foreign | {currency})) if foreign and fx_loader else None

    def rate(code: str | None, day: date) -> float | None:
        if code is None or code not in foreign:
            return 1.0
        return rates.rate(code, currency, day) if rates is not None else None

    snaps = _snapshots(state, portfolio_id, positions, foreign, rate)
    moves: list[CashMove] = []
    for before, after in zip(snaps, snaps[1:], strict=False):
        inside = [a for a in activities if before.day < a["day"] <= after.day]
        move = _rest(before, after, inside, rate)
        if move is not None:
            moves.append(move)
    return _netted(moves)


def explained(moves: Sequence[CashMove], flows: Sequence[tuple[date, float]]) -> set[int]:
    """Which of ``flows`` (day and signed amount) a move of the account
    bears out: the same direction, within :data:`NET_DAYS` days and no more
    money than moved. Each move is used up once."""
    left = [m.amount for m in moves]
    found: set[int] = set()
    for i, (day, amount) in sorted(enumerate(flows), key=lambda f: f[1][0]):
        for j, m in enumerate(moves):
            near = m.since - timedelta(days=NET_DAYS) <= day <= m.day + timedelta(days=NET_DAYS)
            if near and amount * left[j] > 0 and abs(amount) <= abs(left[j]) + m.noise:
                left[j] -= amount
                found.add(i)
                break
    return found


def _synced_account(state: SqliteState, portfolio_id: str) -> str | None:
    """The account currency of a portfolio a broker sync fills."""
    if not state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'broker_activities'"
    ):
        return None
    rows = state.sql(
        "SELECT c.provider, COALESCE(a.currency, p.base_currency, 'USD') AS currency"
        " FROM portfolios p JOIN broker_connections c ON c.id = p.broker_connection_id"
        " LEFT JOIN broker_accounts a ON a.connection_id = c.id"
        " AND a.external_account_id = p.external_account_id WHERE p.id = ?",
        [portfolio_id],
    )
    if not rows or rows[0]["provider"] == CSV_PROVIDER:
        return None
    return str(rows[0]["currency"]).upper()


def _positions(state: SqliteState, portfolio_id: str) -> list[Any]:
    return state.sql(
        "SELECT b.snapshot_id, b.raw_symbol, b.ticker, b.quantity, b.price, b.market_value,"
        " b.currency FROM broker_positions b JOIN portfolio_snapshots s ON s.id = b.snapshot_id"
        " WHERE s.portfolio_id = ? AND s.source = 'sync'",
        [portfolio_id],
    )


def _activities(state: SqliteState, portfolio_id: str) -> list[dict[str, Any]]:
    doubled = matched_import_ids(state, portfolio_id)
    return [
        {**dict(r), "day": date.fromisoformat(str(r["trade_date"])[:10])}
        for r in state.sql(
            "SELECT id, kind, raw_symbol, ticker, quantity, price, amount, currency, trade_date"
            " FROM broker_activities WHERE portfolio_id = ? AND trade_date IS NOT NULL"
            " AND kind <> 'split'",
            [portfolio_id],
        )
        if int(r["id"]) not in doubled
    ]


def _snapshots(
    state: SqliteState,
    portfolio_id: str,
    positions: Iterable[Any],
    foreign: set[str],
    rate: Callable[[str | None, date], float | None],
) -> list[_Snap]:
    by_snapshot: dict[int, list[Any]] = {}
    for p in positions:
        by_snapshot.setdefault(int(p["snapshot_id"]), []).append(p)
    out: list[_Snap] = []
    for s in state.sql(
        "SELECT id, as_of, cash, total_value, positions_json FROM portfolio_snapshots"
        " WHERE portfolio_id = ? AND source = 'sync' ORDER BY as_of",
        [portfolio_id],
    ):
        day = date.fromisoformat(str(s["as_of"])[:10])
        rows = by_snapshot.get(int(s["id"]), [])
        held: dict[str, _Held] = {}
        unread = not rows and bool(json.loads(s["positions_json"] or "{}"))
        for p in rows:
            per = rate(p["currency"], day)
            quantity = float(p["quantity"])
            if per is None:
                unread = True
                continue
            value = p["market_value"]
            if value is None and p["price"] is not None:
                value = quantity * float(p["price"])
            each = float(value) / quantity * per if value is not None and quantity else None
            held[_name(p["ticker"], p["raw_symbol"])] = _Held(quantity, each)
        out.append(
            _Snap(
                day,
                float(s["cash"]),
                float(s["total_value"]),
                held,
                unread,
                any(p["currency"] in foreign for p in rows),
            )
        )
    return out


def _rest(
    before: _Snap,
    after: _Snap,
    listed: Iterable[Mapping[str, Any]],
    rate: Callable[[str | None, date], float | None],
) -> CashMove | None:
    """What neither the listed activities nor the positions explain."""
    if before.unread or after.unread:
        return None
    rest = after.cash - before.cash
    noise = max(MIN_AMOUNT, MIN_SHARE * max(abs(before.total), abs(after.total)))
    traded: dict[str, float] = {}
    foreign = before.foreign or after.foreign
    for a in listed:
        per = rate(a["currency"], a["day"])
        amount = a["amount"]
        if a["kind"] == "trade":
            quantity = float(a["quantity"] or 0.0)
            name = _name(a["ticker"], a["raw_symbol"])
            traded[name] = traded.get(name, 0.0) + quantity
            if amount is None and a["price"] is not None:
                amount = -quantity * float(a["price"])
        if amount is None:
            continue
        if per is None:
            return None
        foreign = foreign or per != 1.0
        rest -= float(amount) * per
    if foreign:
        noise += CASH_NOISE * max(abs(before.cash), abs(after.cash))
    none = _Held(0.0, None)
    for name in sorted({*before.held, *after.held, *traded}):
        old, new = before.held.get(name, none), after.held.get(name, none)
        unlisted = new.quantity - old.quantity - traded.get(name, 0.0)
        if abs(unlisted) <= 1e-9 or (name not in traded and _split(old, new)):
            continue
        prices = [h.each for h in (old, new) if h.each is not None]
        if not prices:
            return None
        each = sum(prices) / len(prices)
        rest += unlisted * each
        noise += abs(unlisted) * (PRICE_NOISE * abs(each) + (max(prices) - min(prices)) / 2)
    return CashMove(day=after.day, since=before.day, amount=rest, noise=noise)


def _split(old: _Held, new: _Held) -> bool:
    if not (old.quantity > 0 and new.quantity > 0 and old.each and new.each):
        return False
    was, now = old.quantity * old.each, new.quantity * new.each
    return (
        abs(new.quantity / old.quantity - 1.0) > SPLIT_SHARES and abs(now / was - 1.0) < SPLIT_VALUE
    )


def _netted(moves: list[CashMove]) -> list[CashMove]:
    """Cancel rests of opposite sign that are close together, then drop the
    ones inside their noise."""
    left = [m.amount for m in moves]
    for i, m in enumerate(moves):
        for j in range(i + 1, len(moves)):
            if moves[j].since > m.day + timedelta(days=NET_DAYS):
                break
            if left[i] * left[j] < 0:
                shared = min(abs(left[i]), abs(left[j]))
                left[i] -= shared if left[i] > 0 else -shared
                left[j] -= shared if left[j] > 0 else -shared
    return [
        CashMove(m.day, m.since, round(rest, 2), round(m.noise, 2))
        for m, rest in zip(moves, left, strict=True)
        if abs(rest) > m.noise
    ]
