"""Coins an exchange account holds that no order of Stonks bought, and what
the trader decides about them (REQ-LEAD-COIN-17).

The book trades only what it owns (:mod:`stonks.production.ownership`): the
net of its own fills. A coin deposited, earned or bought at the exchange
itself is an outside holding, and Stonks never sells it. Three things change
what the book owns without a fill, each one row of ``coin_holding_changes``:

- **adopted**: the trader handed an outside coin over. Its strategies may
  sell it from then on.
- **released**: the trader took it back, at most what was handed over and is
  still there.
- **withdrawn**: coins left the exchange. Outside coins count as gone first.
  Only when less is left than the book owns does the rest leave the book, so
  a withdrawal is no false difference between the ledger and the account.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

from stonks.accounts.audit import AuditLog
from stonks.accounts.coins import coin_quote, exchange_of
from stonks.accounts.models import AccountsError
from stonks.accounts.scope import Scope, owned_portfolio
from stonks.logging import get_logger
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.connections.base import Activity

__all__ = ["CoinHolding", "adopt_coin", "book_withdrawals", "changed_units", "coin_holdings"]

_log = get_logger("stonks.production.coin_holdings")
#: Exchanges count to 8 decimals or a little more. Less than this is noise.
_EPS = 5e-9


@dataclass(frozen=True)
class CoinHolding:
    """One coin in the account, as the last sync saw it."""

    ticker: str
    quantity: float
    #: The part Stonks bought or was handed, which strategies may sell.
    managed: float
    #: The part of ``managed`` the trader handed over and can take back.
    adopted: float
    price: float | None

    @property
    def outside(self) -> float:
        rest = self.quantity - self.managed
        return rest if rest > _EPS else 0.0


def _recorded(state: SqliteState) -> bool:
    return bool(
        state.sql(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'coin_holding_changes'"
        )
    )


def changed_units(
    state: SqliteState,
    portfolio_id: str,
    *,
    before: date | None = None,
    until: datetime | None = None,
) -> dict[str, float]:
    """What the changes add to the book's holdings per coin. Practice at the
    exchange has a book of its own, which they do not touch."""
    if not _recorded(state):
        return {}
    rows = state.sql(
        "SELECT ticker, quantity, at FROM coin_holding_changes WHERE portfolio_id = ?",
        [portfolio_id],
    )
    if not rows:
        return {}
    from stonks.production.live.practice import practice_stay

    if practice_stay(state, portfolio_id) is not None:
        return {}
    out: dict[str, float] = {}
    for r in rows:
        at = datetime.fromisoformat(str(r["at"]))
        if (before is not None and at.date() >= before) or (until is not None and at > until):
            continue
        out[r["ticker"]] = out.get(r["ticker"], 0.0) + float(r["quantity"])
    return out


def coin_holdings(state: SqliteState, portfolio_id: str, now: datetime) -> list[CoinHolding]:
    """Every coin the last sync found in the account, by ticker."""
    from stonks.production.ownership import manual_positions, owned_positions

    rows = state.sql(
        "SELECT b.ticker, SUM(b.quantity) AS quantity, MAX(b.price) AS price"
        " FROM broker_positions b JOIN portfolio_snapshots s ON s.id = b.snapshot_id"
        " WHERE b.portfolio_id = ? AND b.ticker IS NOT NULL AND s.id = ("
        "  SELECT id FROM portfolio_snapshots WHERE portfolio_id = ? AND source = 'sync'"
        "  ORDER BY as_of DESC, id DESC LIMIT 1) GROUP BY b.ticker ORDER BY b.ticker",
        [portfolio_id, portfolio_id],
    )
    owned = owned_positions(state, portfolio_id, None, on=now.date())
    by_hand = manual_positions(state, portfolio_id, None, on=now.date())
    handed = _handed_over(state, portfolio_id)
    out: list[CoinHolding] = []
    for r in rows:
        ticker, held = str(r["ticker"]), float(r["quantity"])
        if coin_quote(ticker) is None:
            continue
        mine = max(owned.get(ticker, 0.0), 0.0)
        theirs = max(by_hand.get(ticker, 0.0), 0.0)
        managed = min(mine + theirs, held)
        out.append(
            CoinHolding(
                ticker,
                held,
                managed,
                max(min(handed.get(ticker, 0.0), mine, held), 0.0),
                float(r["price"]) if r["price"] is not None else None,
            )
        )
    return out


def _handed_over(state: SqliteState, portfolio_id: str) -> dict[str, float]:
    rows = state.sql(
        "SELECT ticker, SUM(quantity) AS q FROM coin_holding_changes WHERE portfolio_id = ?"
        " AND kind IN ('adopted', 'released') GROUP BY ticker",
        [portfolio_id],
    )
    return {str(r["ticker"]): float(r["q"]) for r in rows}


def adopt_coin(
    state: SqliteState,
    scope: Scope,
    portfolio_id: str,
    ticker: str,
    quantity: float,
    now: datetime,
    *,
    release: bool = False,
) -> CoinHolding:
    """Hand ``quantity`` of an outside coin to the portfolio's strategies,
    or take it back with ``release``. Never more than the last sync found."""
    with state.transaction():
        owned_portfolio(state, scope, portfolio_id)
        if exchange_of(state, portfolio_id) is None:
            raise AccountsError("only a portfolio at a connected crypto exchange has outside coins")
        from stonks.production.live.practice import practice_stay

        if practice_stay(state, portfolio_id) is not None:
            raise AccountsError(
                "practice trades no real coin, so there is nothing to hand over yet"
            )
        found = next(
            (h for h in coin_holdings(state, portfolio_id, now) if h.ticker == ticker), None
        )
        most = 0.0 if found is None else (found.adopted if release else found.outside)
        if found is None or not 0 < quantity <= most + _EPS:
            if release:
                raise AccountsError(f"at most {most:.8g} {ticker} can be taken back")
            raise AccountsError(f"at most {most:.8g} {ticker} came from outside Stonks")
        change = min(quantity, most)
        _write(
            state, portfolio_id, ticker, -change if release else change,
            "released" if release else "adopted", found.price, now, scope.actor,
        )  # fmt: skip
        AuditLog(state).record(
            scope.actor,
            "portfolio.coin_released" if release else "portfolio.coin_adopted",
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={"ticker": ticker, "quantity": change},
        )
        return next(h for h in coin_holdings(state, portfolio_id, now) if h.ticker == ticker)


def book_withdrawals(
    state: SqliteState,
    portfolio_id: str,
    held: Mapping[str, float],
    new: Sequence[Activity],
    now: datetime,
) -> dict[str, float]:
    """Take out of the book what the withdrawals ``new`` in this sync took
    from the account below what the book owns. ``held`` is the account now.
    A shortfall no withdrawal explains stays: that is a difference for
    reconciliation to find. Returns the units taken per coin."""
    from stonks.production.ownership import ledger_positions_at

    left: dict[str, float] = {}
    prices: dict[str, float | None] = {}
    for a in new:
        if a.kind == "withdrawal" and a.ticker is not None and a.quantity:
            left[a.ticker] = left.get(a.ticker, 0.0) + abs(a.quantity)
            prices[a.ticker] = a.price
    if not left or not _recorded(state):
        return {}
    owned = ledger_positions_at(state, portfolio_id, now, None)
    out: dict[str, float] = {}
    for ticker, units in left.items():
        taken = min(owned.get(ticker, 0.0) - held.get(ticker, 0.0), units)
        if taken <= _EPS:
            continue
        _write(
            state, portfolio_id, ticker, -taken, "withdrawn", prices[ticker], now, "system:sync"
        )  # fmt: skip
        AuditLog(state).record(
            "system:sync",
            "portfolio.coin_withdrawn",
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={"ticker": ticker, "quantity": taken},
        )
        _log.info("coins.withdrawn", portfolio_id=portfolio_id, ticker=ticker, quantity=taken)
        out[ticker] = taken
    return out


def _write(
    state: SqliteState,
    portfolio_id: str,
    ticker: str,
    quantity: float,
    kind: str,
    price: float | None,
    now: datetime,
    actor: str,
) -> None:
    state.execute(
        "INSERT INTO coin_holding_changes (portfolio_id, ticker, quantity, kind, price, at,"
        " by_actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [portfolio_id, ticker, quantity, kind, price, now.isoformat(), actor, now.isoformat()],
    )
