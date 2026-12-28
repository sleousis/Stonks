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

The same trail says what became of each cancel (REQ-PORT-HALT-9). A run
first writes the orders it is about to cancel (:data:`START_ACTION`), then
one row per order as its result comes (:data:`RESULT_ACTION`), then the
summary. :func:`cancel_outcomes` reads them with the order ledger, so an
open console sees each result when it arrives. A run that died before its
summary counts as failed after :data:`STALE_AFTER`, so its cancels are
tried again.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK
from stonks.execution.brokers.base import close_broker, ensure_broker_ready
from stonks.execution.cancel import CancelResult, cancel_working_orders, working_order_ids
from stonks.execution.reconcile import NON_TERMINAL_STATUSES
from stonks.logging import get_logger
from stonks.production.halts import Halt, list_halts
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.halt_cancels")

#: The audit action that lists each cancel the kill switch sent or failed.
CANCEL_ACTION = "kill_switch.cancel_orders"
#: The orders a cancel run is about to cancel, written before the first one.
START_ACTION = "kill_switch.cancel_start"
#: What one order's cancel came to, written as it comes.
RESULT_ACTION = "kill_switch.cancel_result"
#: The first cancel reaches the broker within this many seconds of the press
#: of Stop trading (owner decision PORT7).
FIRST_CANCEL_SECONDS = 5.0
#: A run with no summary after this long died: its cancels did not go out.
STALE_AFTER = timedelta(minutes=5)
#: Who the retry job acts as in the audit trail.
RETRY_ACTOR = "service:halt_cancels"

#: A broker for one portfolio, or ``None`` when it has no external broker.
BrokerOpener = Callable[[str], object | None]


#: ``waiting``: its cancel is on the way. ``sent``: the broker took it and
#: has not confirmed it yet. ``confirmed``: the order no longer works at the
#: broker. ``filled``: it filled before the cancel. ``failed``: see the next step.
CancelStatus = Literal["waiting", "sent", "confirmed", "filled", "failed"]
#: After a failure: Stonks tries ``again`` by itself, or a person cancels it
#: at the broker (``by_hand``).
NextStep = Literal["again", "by_hand"]


@dataclass(frozen=True)
class CancelOutcome:
    """What became of one order a kill switch set out to cancel."""

    client_id: str
    portfolio_id: str
    status: CancelStatus
    at: str
    ticker: str | None = None
    side: str | None = None
    quantity: float | None = None
    next_step: NextStep | None = None


class CancelTrail:
    """Writes one cancel run to the audit trail as it goes."""

    def __init__(
        self, state: SqliteState, actor: str, halt_id: int, portfolio_id: str, ip: str | None = None
    ) -> None:
        self._state = state
        self._actor = actor
        self._halt_id = str(halt_id)
        self._portfolio_id = portfolio_id
        self._ip = ip

    def start(self, client_ids: list[str]) -> None:
        self._write(START_ACTION, {"orders": client_ids})

    def result(self, client_id: str, result: CancelResult) -> None:
        self._write(RESULT_ACTION, {"order": client_id, "result": result})

    def not_reached(self, client_ids: list[str]) -> None:
        """The broker could not be opened, so none of these was asked for."""
        if client_ids:
            self.start(client_ids)
        for client_id in client_ids:
            self.result(client_id, "failed")

    def _write(self, action: str, details: dict[str, Any]) -> None:
        AuditLog(self._state).record(
            self._actor,
            action,
            "risk_halt",
            self._halt_id,
            portfolio_id=self._portfolio_id,
            details=details,
            ip=self._ip,
        )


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


def cancel_outcomes(
    state: SqliteState,
    halt: Halt,
    *,
    portfolios: set[str] | None = None,
    now: datetime | None = None,
) -> list[CancelOutcome]:
    """What became of each order the kill switch ``halt`` set out to cancel,
    in the order they were tried (only in ``portfolios`` when given)."""
    if halt.kind != "kill":
        return []
    now = now or SYSTEM_CLOCK.now()
    seen: dict[str, _Seen] = {}
    for row, details in _trail(state, halt.id):
        pid, at = str(row["portfolio_id"]), str(row["created_at"])
        if row["action"] == START_ACTION:
            for cid in _ids(details, "orders"):
                seen[cid] = _Seen(pid, "waiting", at)
        elif row["action"] == RESULT_ACTION:
            cid = str(details.get("order") or "")
            if cid:
                seen[cid] = _Seen(pid, str(details.get("result")), at)
        else:
            by_hand = bool(details.get("unsupported"))
            for key, result in (("cancelled",) * 2, ("not_cancelled", "gone"), ("failed",) * 2):
                for cid in _ids(details, key):
                    seen[cid] = _Seen(pid, result, at, by_hand=by_hand)
    if portfolios is not None:
        seen = {cid: s for cid, s in seen.items() if s.portfolio_id in portfolios}
    orders = _orders(state, list(seen))
    return [_outcome(cid, s, orders.get(cid), now) for cid, s in seen.items()]


@dataclass(frozen=True)
class _Seen:
    portfolio_id: str
    #: ``waiting`` or a :data:`CancelResult`.
    result: str
    at: str
    by_hand: bool = False


def _outcome(cid: str, seen: _Seen, order: Any | None, now: datetime) -> CancelOutcome:
    """The ledger has the last word on an order that no longer works. While
    it still works, the trail says how far its cancel got."""
    status: CancelStatus
    step: NextStep | None = None
    ledger = order["status"] if order is not None else None
    if ledger == "filled":
        status = "filled"
    elif ledger is not None and ledger not in NON_TERMINAL_STATUSES:
        status = "confirmed"
    elif seen.result == "cancelled":
        status = "sent"
    elif seen.result == "waiting" and not _stale(seen.at, now):
        status = "waiting"
    else:
        # ``gone``: the broker knows no such order while the ledger has it
        # working, so nobody but a person can tell.
        status = "failed"
        step = "by_hand" if seen.by_hand or seen.result == "gone" else "again"
    return CancelOutcome(
        client_id=cid,
        portfolio_id=seen.portfolio_id,
        status=status,
        at=seen.at,
        ticker=order["ticker"] if order is not None else None,
        side=order["side"] if order is not None else None,
        quantity=float(order["quantity"]) if order is not None else None,
        next_step=step,
    )


def _stale(at: str, now: datetime) -> bool:
    started = datetime.fromisoformat(at)
    started = started if started.tzinfo else started.replace(tzinfo=UTC)
    return now - started > STALE_AFTER


def _orders(state: SqliteState, client_ids: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for i in range(0, len(client_ids), 500):
        chunk = client_ids[i : i + 500]
        rows = state.sql(
            "SELECT client_id, ticker, side, quantity, status FROM orders"
            f" WHERE client_id IN ({', '.join('?' for _ in chunk)})",
            chunk,
        )
        out.update({r["client_id"]: r for r in rows})
    return out


def _ids(details: dict[str, Any], key: str) -> list[str]:
    return [str(cid) for cid in details.get(key) or []]


def _trail(state: SqliteState, halt_id: int) -> list[tuple[Any, dict[str, Any]]]:
    """The cancel rows of one halt with their details, oldest first."""
    rows = state.sql(
        "SELECT action, portfolio_id, details_json, created_at FROM audit_log"
        " WHERE action IN (?, ?, ?) AND target_kind = 'risk_halt' AND target_id = ? ORDER BY id",
        [START_ACTION, RESULT_ACTION, CANCEL_ACTION, str(halt_id)],
    )
    out: list[tuple[Any, dict[str, Any]]] = []
    for row in rows:
        if not row["portfolio_id"]:
            continue
        try:
            details = json.loads(row["details_json"] or "{}")
        except ValueError:
            details = {}
        out.append((row, details if isinstance(details, dict) else {}))
    return out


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
                **({"not_cancelled": list(summary.not_cancelled)} if summary.not_cancelled else {}),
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
    """The failed cancels of the latest run per portfolio. A run that died
    before its summary failed as a whole. A broker that cannot cancel is not
    tried again: a person cancels there."""
    now = SYSTEM_CLOCK.now()
    latest: dict[str, list[str]] = {}
    started: dict[str, tuple[str, list[str]]] = {}
    for row, details in _trail(state, halt_id):
        pid = str(row["portfolio_id"])
        if row["action"] == START_ACTION:
            started[pid] = (str(row["created_at"]), _ids(details, "orders"))
        elif row["action"] == CANCEL_ACTION:
            started.pop(pid, None)
            latest[pid] = [] if details.get("unsupported") else _ids(details, "failed")
    for pid, (at, ids) in started.items():
        if _stale(at, now):
            latest[pid] = ids
    return latest


__all__ = [
    "CANCEL_ACTION",
    "FIRST_CANCEL_SECONDS",
    "RESULT_ACTION",
    "RETRY_ACTOR",
    "START_ACTION",
    "CancelOutcome",
    "CancelTrail",
    "RetryRun",
    "cancel_outcomes",
    "pending_cancels",
    "pending_for",
    "retry_pending_cancels",
]
