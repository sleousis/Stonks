"""Protective stops whose outcome Stonks cannot see (REQ-EXEC-DOWN-5).

A stop works at the broker while Stonks is off, so it may fill meanwhile.
The next reconcile books that fill to the strategy that held the position:
from the broker's live session, or from its official record when the
session no longer reports it (``PastExecutionSource``: IBKR's session keeps
about one day, its Flex statement keeps the rest and is a day behind).

When neither has the fill, the stop is **lost**: the broker does not know
the order any more while the book still holds the position it protects. It
may have filled or ended. ``startup_reconcile`` then reports it as
unresolved, so the book decides and sends nothing until one of these
happens:

- the official record lists the fill and the next reconcile books it;
- a person looks in the broker's own app and says what happened
  (:func:`settle_stop`, ``stonks reconcile settle-stop``).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK, Clock, today
from stonks.execution.order_state import TERMINAL, current_state, write_state
from stonks.logging import get_logger
from stonks.production.ledger import ledger_columns
from stonks.production.ownership import owned_positions
from stonks.store.state import SqliteState

__all__ = ["SETTLED_ACTION", "SettleError", "filled_without_fills", "lost_stops", "settle_stop"]

_log = get_logger("stonks.production.live.lost_stops")

#: The audit action of a stop a person settled by hand.
SETTLED_ACTION = "live.stop_settled"
_EPS = 1e-9
#: States :func:`lost_stops` leaves alone: an ``unknown`` order already
#: holds the book.
_SKIP = TERMINAL | {"unknown"}


class SettleError(ValueError):
    """A stop that cannot be settled by hand."""


def _recorded(state: SqliteState) -> bool:
    return {"protective", "origin", "state"} <= ledger_columns(state, "orders")


def filled_without_fills(state: SqliteState, portfolio_id: str) -> list[str]:
    """Protective stops the broker called filled while no execution of them
    was ever booked, oldest first."""
    if not _recorded(state):
        return []
    rows = state.sql(
        "SELECT client_id FROM orders o WHERE portfolio_id = ? AND protective = 1"
        " AND status = 'filled'"
        " AND NOT EXISTS (SELECT 1 FROM fills f WHERE f.order_client_id = o.client_id)"
        " ORDER BY created_at, rowid",
        [portfolio_id],
    )
    return [str(r["client_id"]) for r in rows]


def lost_stops(
    state: SqliteState,
    portfolio_id: str,
    unknown: Sequence[str] = (),
    *,
    clock: Clock = SYSTEM_CLOCK,
) -> tuple[str, ...]:
    """The book's protective stops with an open outcome: of ``unknown`` (the
    orders the broker no longer knows) those that were working, plus those
    filled with no fill booked. Only while the book still holds the position
    the stop closes: with nothing held there is no fill left to book. A stop
    a person attached to their own entry is theirs and never holds a book.
    Whether the position is still held is read from the state store alone,
    with the splits the daily run recorded."""
    if not _recorded(state):
        return ()
    filled = filled_without_fills(state, portfolio_id)
    wanted = list(dict.fromkeys([*unknown, *filled]))
    if not wanted:
        return ()
    marks = ",".join("?" for _ in wanted)
    rows = state.sql(
        "SELECT client_id, ticker, side, state FROM orders WHERE portfolio_id = ?"
        f" AND protective = 1 AND origin <> 'manual' AND client_id IN ({marks})"
        " ORDER BY created_at, rowid",
        [portfolio_id, *wanted],
    )
    if not rows:
        return ()
    owned = owned_positions(state, portfolio_id, None, on=today(clock))
    out: list[str] = []
    for r in rows:
        if r["client_id"] not in filled and r["state"] in _SKIP:
            continue
        held = owned.get(r["ticker"], 0.0)
        if (held if r["side"] == "sell" else -held) > _EPS:
            out.append(str(r["client_id"]))
    return tuple(out)


def settle_stop(
    state: SqliteState,
    client_id: str,
    *,
    actor: str,
    reason: str,
    price: float | None = None,
    filled_at: datetime | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> dict[str, Any]:
    """Record what a person read in the broker's own app about a lost stop:
    it filled at ``price`` on ``filled_at``, or (no price) it ended with no
    fill and is marked cancelled, so the next sync places a new one. The
    fill counts for the strategy that held the position, like any stop
    fill. Writes an ``audit_log`` row."""
    from stonks.execution.brokers.base import Execution
    from stonks.execution.reconcile import book_executions

    if not reason.strip():
        raise SettleError("a reason is required")
    rows = state.sql(
        "SELECT o.ticker, o.side, o.quantity, o.portfolio_id, o.protective, o.origin,"
        " (SELECT COALESCE(SUM(f.quantity), 0) FROM fills f"
        "   WHERE f.order_client_id = o.client_id) AS booked"
        " FROM orders o WHERE o.client_id = ?",
        [client_id],
    )
    if not rows:
        raise SettleError(f"no order {client_id!r}")
    row = rows[0]
    portfolio_id = str(row["portfolio_id"])
    if not row["protective"] or row["origin"] == "manual":
        raise SettleError(f"{client_id} is not a protective stop Stonks placed")
    current = current_state(state, client_id)
    no_fill_booked = client_id in filled_without_fills(state, portfolio_id)
    if current is None or (current in TERMINAL and not no_fill_booked):
        raise SettleError(f"{client_id} already ended ({current}): nothing to settle")
    details: dict[str, Any] = {"ticker": row["ticker"], "reason": reason.strip()}
    if price is None:
        if no_fill_booked:
            raise SettleError(f"the broker says {client_id} filled: give its price and day")
        with state.transaction():
            write_state(
                state, client_id, "cancelled", reason="ended at the broker, no fill", clock=clock
            )
            details["outcome"] = "not_filled"
            _audit(state, actor, client_id, portfolio_id, details)
        return details
    if price <= 0 or filled_at is None:
        raise SettleError("a fill needs a price above 0 and its day")
    if filled_at > clock.now():
        raise SettleError("the fill cannot be in the future")
    quantity = float(row["quantity"]) - float(row["booked"])
    with state.transaction():
        book_executions(
            state,
            [
                Execution(
                    broker_exec_id=f"by-hand:{client_id}",
                    client_id=client_id,
                    ticker=str(row["ticker"]),
                    side=row["side"],
                    quantity=quantity,
                    price=price,
                    executed_at=filled_at,
                )
            ],
            portfolio_id=portfolio_id,
            clock=clock,
        )
        details |= {"outcome": "filled", "price": price, "quantity": quantity,
                    "filled_at": filled_at.isoformat()}  # fmt: skip
        _audit(state, actor, client_id, portfolio_id, details)
    return details


def _audit(
    state: SqliteState, actor: str, client_id: str, portfolio_id: str, details: dict[str, Any]
) -> None:
    AuditLog(state).record(
        actor, SETTLED_ACTION, "order", client_id, portfolio_id=portfolio_id, details=details
    )
    _log.info("live.stop_settled", client_id=client_id, outcome=details["outcome"])
