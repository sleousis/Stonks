"""End the engine's working orders when a session ends or the engine stops
(REQ-ADV-ROUTER-10, REQ-ADV-PROC-10).

An intraday order is a day order: after the close it can never fill. The
broker normally says so and reconciliation writes it. This module makes
sure of it, so no order of one session is still open in the ledger in the
next one:

- **The session is over.** Each working order is cancelled at the broker
  (a no-op for one that is gone) and synced. One the broker still lists as
  working is marked ``expired`` (or ``cancelled`` when it was never sent or
  was being cancelled). An order the broker does not answer for stays open,
  since a last fill may still come in, and the next start settles it. An
  ``unknown`` order also waits for reconciliation, which blocks the next
  start until it knows.
- **The engine stops during the session.** ``[engine] on_stop_orders``
  says what happens at a real broker: ``cancel`` every working order,
  ``cancel_openings`` (the default: closes go on working, P28) or ``keep``.
  Nothing is marked that the broker did not confirm. A simulated book's
  orders live in the process, so they always end with it.

Only orders the engine sent count: they carry the decision bar in their
decision context and no tick id. The daily run's queued orders, a person's
orders and protective stops on a shared portfolio are never touched.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.execution.brokers.base import OrderCanceller, OrderState, OrderStateSource
from stonks.execution.order_state import TERMINAL, current_state, write_state
from stonks.execution.reconcile import NON_TERMINAL_STATUSES, reconcile_order
from stonks.logging import get_logger
from stonks.production.ledger import ledger_filter
from stonks.store.state import SqliteState

_log = get_logger("stonks.engine.session_end")


@dataclass(frozen=True)
class EngineOrder:
    client_id: str
    ticker: str
    side: str
    opening: bool


@dataclass(frozen=True)
class EndedOrders:
    #: Client ids that ended now.
    ended: tuple[str, ...] = ()
    #: Client ids still open: unknown, or the broker did not answer.
    left: tuple[str, ...] = ()


def open_engine_orders(
    state: SqliteState, portfolio_id: str, *, before: datetime | None = None
) -> list[EngineOrder]:
    """The engine's orders of ``portfolio_id`` that are still open, oldest
    first. ``before``: only those decided before that moment."""
    where, params = ledger_filter(state, "orders", portfolio_id)
    marks = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    rows = state.sql(
        f"SELECT * FROM orders WHERE status IN ({marks}) AND {where} AND tick_id IS NULL"
        " ORDER BY created_at, client_id",
        [*NON_TERMINAL_STATUSES, *params],
    )
    out: list[EngineOrder] = []
    for row in rows:
        r = dict(row)
        if not _decided_by_engine(r.get("decision_context_json")):
            continue
        if before is not None and _when(r) >= before:
            continue
        effect = r.get("position_effect")
        opening = effect == "open" or (effect is None and r["side"] == "buy")
        out.append(EngineOrder(r["client_id"], r["ticker"], r["side"], opening))
    return out


def ended_reason(order: EngineOrder, *, session_over: bool) -> str:
    """Why the order ended, for the owner."""
    what = f"this order to {order.side} {order.ticker}"
    if session_over:
        return f"The session ended before {what} was done, so the rest of it expired."
    return f"The engine was stopped before {what} was done, so the rest of it was cancelled."


def end_working_orders(
    broker: object,
    state: SqliteState,
    portfolio_id: str,
    *,
    session_over: bool,
    openings_only: bool = False,
    before: datetime | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> EndedOrders:
    """End the engine's open orders of ``portfolio_id``. See the module
    doc. One order's failure is logged and never stops the others."""
    ended: list[str] = []
    left: list[str] = []
    for order in open_engine_orders(state, portfolio_id, before=before):
        if openings_only and not order.opening:
            continue
        try:
            done = _end_one(broker, state, order, session_over=session_over, clock=clock)
        except Exception as exc:
            _log.warning("engine.order_not_ended", client_id=order.client_id, error=str(exc))
            done = False
        (ended if done else left).append(order.client_id)
    if ended or left:
        _log.info(
            "engine.working_orders_ended",
            portfolio_id=portfolio_id,
            session_over=session_over,
            ended=ended,
            left=left,
        )
    return EndedOrders(ended=tuple(ended), left=tuple(left))


def explain_ended(
    state: SqliteState, orders: list[EngineOrder], *, session_over: bool
) -> list[str]:
    """Write the reason on those of ``orders`` that ended before they were
    done and have none. Returns their client ids."""
    out: list[str] = []
    for order in orders:
        if current_state(state, order.client_id) not in ("cancelled", "expired"):
            continue
        state.execute(
            "UPDATE orders SET status_reason = COALESCE(status_reason, ?) WHERE client_id = ?",
            [ended_reason(order, session_over=session_over), order.client_id],
        )
        out.append(order.client_id)
    return out


def _end_one(
    broker: object, state: SqliteState, order: EngineOrder, *, session_over: bool, clock: Clock
) -> bool:
    cid = order.client_id
    if isinstance(broker, OrderCanceller):
        broker.cancel_order(cid)
    if isinstance(broker, OrderStateSource):
        reconcile_order(broker, state, cid, now=clock.now(), reject_unknown=False)
    current = current_state(state, cid)
    if current is None or current == "unknown":
        return False
    if current not in TERMINAL:
        if not session_over:
            return False
        target: OrderState = "cancelled" if current in ("pending", "pending_cancel") else "expired"
        write_state(state, cid, target, clock=clock)
    explain_ended(state, [order], session_over=session_over)
    return True


def _decided_by_engine(context: object) -> bool:
    if not isinstance(context, str) or not context:
        return False
    try:
        data = json.loads(context)
    except ValueError:
        return False
    return isinstance(data, dict) and bool(data.get("interval"))


def _when(row: dict[str, object]) -> datetime:
    at = datetime.fromisoformat(str(row.get("decided_at") or row["created_at"]))
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)
