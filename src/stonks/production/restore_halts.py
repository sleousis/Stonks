"""Halts a restore opens on live books (REQ-OPS-BAK-18, P40, P41).

A backup is a picture of the ledger at one moment. The broker has moved on
since then: orders filled, tickets were approved, positions changed. So
after a restore every live book stops (``halt = all``, buys and sells)
until it is shown to match the broker again.

- :func:`halt_live_books` opens a ``broker_drift`` halt that stops every
  order on each portfolio at a broker (``broker_paper`` and up, or the
  default book when the system broker is live). It writes one
  ``restore.halt`` audit row per halt, which marks it as a restore halt.
- :func:`hold_until_healthy` opens the global operational halt, so no book
  buys until a health check has passed on the restored data
  (REQ-PORT-CC-10). Every other halt stays as the backup had it.
- :func:`restore_halt_blockers` says why such a halt may not be cleared
  yet: each portfolio it covers needs a ``clean`` or ``warn`` reconcile
  report taken after the restore, and no ticket from before the restore
  may still wait to be sent. Clearing then stays the usual logged action
  of an admin with a reason (``app/halts.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.core.progress import counted
from stonks.logging import get_logger
from stonks.production.halts import Halt, escalate_halt, halts_enabled, trip_halt
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.restore_halts")

#: Who restore halts and replayed deletions are recorded under.
RESTORE_ACTOR = "service:restore"
#: The audit action that marks a halt as opened by a restore.
RESTORE_HALT_ACTION = "restore.halt"
#: Reconcile statuses that let a restore halt be cleared.
_CLEAN = ("clean", "warn")
#: Ticket statuses that could still turn into an order.
_WAITING = ("awaiting_approval", "approved")


@dataclass(frozen=True)
class RestoreHalt:
    portfolio_id: str
    halt_id: int


def _has_table(state: SqliteState, name: str) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name])
    return bool(rows)


def books_at_a_broker(state: SqliteState, settings: Any | None = None) -> list[str]:
    """Active portfolios past ``sim_paper``, plus the ones trading real
    money under ``settings`` (the default book on a live system broker)."""
    from stonks.production.live.gates import live_portfolios

    found = set(live_portfolios(state))
    if settings is not None:
        from stonks.production.live.real_money import real_money_portfolios

        found |= set(real_money_portfolios(state, settings))
    return sorted(found)


def halt_live_books(
    state: SqliteState,
    *,
    backup_id: str,
    settings: Any | None = None,
) -> list[RestoreHalt]:
    """Stop every order on each book at a broker after a restore. An open
    ``buys`` halt of the same kind is escalated to ``all``."""
    if not halts_enabled(state):
        return []
    reason = (
        f"restored from backup {backup_id}: the ledger may not match the broker. "
        "Run a reconcile, then an admin clears this halt with a reason"
    )
    out: list[RestoreHalt] = []
    for portfolio_id in books_at_a_broker(state, settings):
        halt, _ = trip_halt(
            state,
            "broker_drift",
            reason=reason,
            actor=RESTORE_ACTOR,
            portfolio_id=portfolio_id,
            halt="all",
        )
        if halt.halt != "all":
            halt = escalate_halt(state, halt.id, actor=RESTORE_ACTOR, reason=reason)
        AuditLog(state).record(
            RESTORE_ACTOR,
            RESTORE_HALT_ACTION,
            "risk_halt",
            str(halt.id),
            portfolio_id=portfolio_id,
            details={"backup_id": backup_id},
        )
        out.append(RestoreHalt(portfolio_id=portfolio_id, halt_id=halt.id))
    if out:
        _log.warning(
            "restore.books_halted", backup_id=backup_id, portfolios=[h.portfolio_id for h in out]
        )
    return out


def hold_until_healthy(state: SqliteState, *, backup_id: str) -> int | None:
    """Keep the global operational halt on after a restore until a health
    check passes (REQ-PORT-CC-10): the restored prices may be old, and a run
    may have been cut off. One the backup already had stays as it was. The
    halt's id, ``None`` without the halt table."""
    if not halts_enabled(state):
        return None
    halt, created = trip_halt(
        state,
        "operational",
        reason=f"restored from backup {backup_id}: waiting for a health check to pass",
        actor=RESTORE_ACTOR,
        scope="global",
    )
    AuditLog(state).record(
        RESTORE_ACTOR,
        RESTORE_HALT_ACTION,
        "risk_halt",
        str(halt.id),
        details={"backup_id": backup_id},
    )
    _log.warning("restore.held_until_healthy", backup_id=backup_id, halt_id=halt.id, new=created)
    return halt.id


def restored_at(state: SqliteState, halt: Halt) -> datetime | None:
    """When a restore opened ``halt``, or ``None`` when no restore did."""
    rows = state.sql(
        "SELECT created_at FROM audit_log WHERE action = ? AND target_kind = 'risk_halt'"
        " AND target_id = ? ORDER BY id DESC LIMIT 1",
        [RESTORE_HALT_ACTION, str(halt.id)],
    )
    return _parse(rows[0]["created_at"]) if rows else None


def restore_halt_blockers(state: SqliteState, halt: Halt) -> list[str]:
    """Why a halt a restore opened may not be cleared yet, in plain
    sentences. Empty for any other halt, and once the books match."""
    since = restored_at(state, halt)
    if since is None:
        return []
    if halt.kind == "operational":
        return ["Run a health check (stonks health). It closes by itself once the checks pass"]
    if halt.portfolio_id is None:
        return []
    portfolio_id = halt.portfolio_id
    problems: list[str] = []
    if not _clean_reconcile_since(state, portfolio_id, since):
        problems.append(
            f"{portfolio_id} has no clean reconcile since the restore. Run one first"
            f" (stonks reconcile run --portfolio {portfolio_id})"
        )
    waiting = _tickets_waiting(state, portfolio_id, since)
    if waiting:
        problems.append(
            f"{portfolio_id} still has {counted(len(waiting), 'ticket')} from before the restore"
            f" waiting to be sent ({', '.join(waiting[:5])}). Reject them first."
        )
    return problems


def _clean_reconcile_since(state: SqliteState, portfolio_id: str, since: datetime) -> bool:
    if not _has_table(state, "reconcile_reports"):
        return False
    rows = state.sql(
        "SELECT taken_at, status FROM reconcile_reports WHERE portfolio_id = ?"
        " ORDER BY taken_at DESC",
        [portfolio_id],
    )
    for row in rows:
        taken = _parse(row["taken_at"])
        if taken is None or taken < since:
            return False
        # The newest report after the restore decides.
        return row["status"] in _CLEAN
    return False


def _tickets_waiting(state: SqliteState, portfolio_id: str, since: datetime) -> list[str]:
    if not _has_table(state, "order_tickets"):
        return []
    rows = state.sql(
        "SELECT id, created_at FROM order_tickets WHERE portfolio_id = ?"
        f" AND status IN ({', '.join('?' for _ in _WAITING)}) ORDER BY created_at",
        [portfolio_id, *_WAITING],
    )
    out = []
    for row in rows:
        created = _parse(row["created_at"])
        if created is None or created < since:
            out.append(str(row["id"]))
    return out


def _parse(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
