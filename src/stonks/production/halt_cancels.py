"""Cancels the kill switch could not send, retried when the gateway answers
again (REQ-EXEC-HALT-10).

Engaging the kill switch records the halt first and cancels the working
broker orders after. When the gateway is down those cancels fail. The halt
still stands and blocks every later order, and the failed cancels wait
here until the broker answers.

The queue is the audit trail. Each ``kill_switch.cancel_orders`` row lists
the orders whose cancel failed for one halt and one portfolio. A cancel is
pending while three things hold: its kill switch is still in force, it
failed in the latest row for that halt and portfolio, and the ledger still
has the order working. So nothing new is stored, the queue survives a
restart, and a resume ends it.

The ``halt_cancels`` job calls :func:`retry_pending_cancels` every few
minutes. It opens each portfolio's broker, which is the reconnect, and
cancels the orders still working there. Each try writes a new audit row,
marked ``retry``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from stonks.accounts.audit import AuditLog
from stonks.execution.brokers.base import close_broker, ensure_broker_ready
from stonks.execution.cancel import cancel_working_orders, working_order_ids
from stonks.logging import get_logger
from stonks.production.halts import Halt, list_halts
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.halt_cancels")

#: The audit action that lists each cancel the kill switch sent or failed.
CANCEL_ACTION = "kill_switch.cancel_orders"
#: Who the retry job acts as in the audit trail.
RETRY_ACTOR = "service:halt_cancels"

#: A broker for one portfolio, or ``None`` when it has no external broker.
BrokerOpener = Callable[[str], object | None]


def pending_cancels(
    state: SqliteState, *, halt_id: int | None = None, on: date | None = None
) -> dict[tuple[int, str], list[str]]:
    """The cancels still to send, per ``(halt id, portfolio id)``, oldest
    order first. Only kill switches in force ``on`` (default today)."""
    day = on or datetime.now(UTC).date()
    out: dict[tuple[int, str], list[str]] = {}
    for halt in _kills(state, day, halt_id):
        for portfolio_id, failed in _latest_failures(state, halt.id).items():
            working = set(working_order_ids(state, portfolio_id, openings_only=halt.halt == "buys"))
            still = [cid for cid in failed if cid in working]
            if still:
                out[(halt.id, portfolio_id)] = still
    return out


def pending_for(
    state: SqliteState,
    halt: Halt,
    *,
    on: date | None = None,
    portfolios: set[str] | None = None,
) -> list[str]:
    """The cancels still to send for one halt, across its portfolios (only
    ``portfolios`` when given)."""
    day = on or datetime.now(UTC).date()
    if halt.kind != "kill" or not halt.active_on(day):
        return []
    found = pending_cancels(state, halt_id=halt.id, on=day)
    return [
        cid
        for (_, pid), ids in sorted(found.items())
        if portfolios is None or pid in portfolios
        for cid in ids
    ]


@dataclass(frozen=True)
class RetryRun:
    #: ``(halt, portfolio)`` pairs with cancels to send.
    portfolios: int = 0
    #: Orders the broker cancelled this time.
    cancelled: int = 0
    #: Orders still waiting for their cancel.
    pending: int = 0
    #: Brokers that could not be opened.
    errors: tuple[str, ...] = ()

    def detail(self) -> dict[str, object]:
        return {
            "portfolios": self.portfolios,
            "cancelled": self.cancelled,
            "pending": self.pending,
            "errors": list(self.errors),
        }


def retry_pending_cancels(
    state: SqliteState,
    open_broker: BrokerOpener,
    *,
    actor: str = RETRY_ACTOR,
    on: date | None = None,
) -> RetryRun:
    """Try every pending cancel again. A broker that still does not answer
    leaves its cancels queued. Never raises for one portfolio."""
    day = on or datetime.now(UTC).date()
    queue = pending_cancels(state, on=day)
    modes = {h.id: h.halt for h in _kills(state, day, None)}
    cancelled = pending = 0
    errors: list[str] = []
    for (halt_id, portfolio_id), ids in sorted(queue.items()):
        log = _log.bind(halt_id=halt_id, portfolio_id=portfolio_id)
        broker: object | None = None
        try:
            try:
                broker = open_broker(portfolio_id)
                ensure_broker_ready(broker)
            except Exception as exc:
                log.warning("halt_cancels.broker_unavailable", error=str(exc))
                errors.append(f"{portfolio_id}: {exc}")
                pending += len(ids)
                continue
            if broker is None:
                pending += len(ids)
                continue
            summary = cancel_working_orders(
                broker, state, portfolio_id=portfolio_id, openings_only=modes[halt_id] == "buys"
            )
        finally:
            close_broker(broker)
        if summary.unsupported:
            pending += len(ids)
            continue
        cancelled += len(summary.cancelled)
        pending += len(summary.failed)
        AuditLog(state).record(
            actor,
            CANCEL_ACTION,
            "risk_halt",
            str(halt_id),
            portfolio_id=portfolio_id,
            details={
                "cancelled": list(summary.cancelled),
                "failed": list(summary.failed),
                "retry": True,
            },
        )
        log.warning(
            "halt_cancels.retried", cancelled=len(summary.cancelled), failed=len(summary.failed)
        )
    return RetryRun(
        portfolios=len(queue), cancelled=cancelled, pending=pending, errors=tuple(errors)
    )


def _kills(state: SqliteState, day: date, halt_id: int | None) -> list[Halt]:
    return [
        h
        for h in list_halts(state, include_cleared=False, on=day)
        if h.kind == "kill" and h.active_on(day) and (halt_id is None or h.id == halt_id)
    ]


def _latest_failures(state: SqliteState, halt_id: int) -> dict[str, list[str]]:
    """The failed cancels of the latest audit row per portfolio."""
    rows = state.sql(
        "SELECT portfolio_id, details_json FROM audit_log WHERE action = ?"
        " AND target_kind = 'risk_halt' AND target_id = ? ORDER BY id",
        [CANCEL_ACTION, str(halt_id)],
    )
    latest: dict[str, list[str]] = {}
    for row in rows:
        if not row["portfolio_id"]:
            continue
        try:
            failed = json.loads(row["details_json"] or "{}").get("failed") or []
        except ValueError:
            failed = []
        latest[row["portfolio_id"]] = [str(cid) for cid in failed]
    return latest


__all__ = [
    "CANCEL_ACTION",
    "RETRY_ACTOR",
    "RetryRun",
    "pending_cancels",
    "pending_for",
    "retry_pending_cancels",
]
