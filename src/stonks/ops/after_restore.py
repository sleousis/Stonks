"""Make restored state safe to start on (REQ-ACCT-OPS-8, REQ-QUAL-PRIV-4,
REQ-OPS-BAK-18).

A backup is older than the data it replaces. Four things in it must not
come back to life:

- **Sessions.** A session revoked after the backup was taken is open again
  in the backup. Every session is ended, signed in or still waiting for
  the second factor, so everyone signs in again.
- **Deleted accounts.** A person who deleted their account after the
  backup is back in it. Every ``account.deleted`` row in the state the
  restore replaces (the data moved aside, or the live state DB for a
  staged restore) is replayed: the account is erased again, skipping the
  checks that only guard a first deletion. A deletion still in its seven
  days takes the state it had in the replaced data
  (:meth:`stonks.accounts.deletion.AccountDeletion.carry_over`).
- **Live books.** The broker moved on since the backup. Every book at a
  broker is halted until a reconcile passes
  (:mod:`stonks.production.restore_halts`). Halts the backup had stay open,
  and the global operational halt stays on until a health check passes.

- **Revoked API tokens.** A token revoked after the backup is revoked
  again, and each person gets a notice saying which of their tokens still
  work (:mod:`stonks.ops.restored_tokens`, REQ-API-OPS-10).

:func:`secure_restored_state` does all of it on the restored state DB.
:func:`stonks.ops.restore.restore_backup` calls it after migrations.
"""

from __future__ import annotations

import contextlib
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.ops.restored_tokens import (
    read_replaced_tokens,
    revoke_again,
    tell_people,
    working_tokens,
)
from stonks.production.restore_halts import (
    RESTORE_ACTOR,
    RestoreHalt,
    halt_live_books,
    hold_until_healthy,
)
from stonks.store.state import SqliteState

_log = get_logger("stonks.ops.after_restore")

#: The audit action every account deletion writes (``accounts/erasure.py``).
DELETED_ACTION = "account.deleted"


@dataclass
class AfterRestore:
    sessions_ended: int = 0
    #: Users erased again because the replaced state had deleted them.
    deletions_replayed: list[str] = field(default_factory=list)
    halted: list[RestoreHalt] = field(default_factory=list)
    #: The global halt on new buys that ends when a health check passes.
    health_halt_id: int | None = None
    #: API tokens that work, tokens revoked again, and people told about it.
    tokens_working: int = 0
    tokens_revoked: int = 0
    people_told: int = 0


def secure_restored_state(
    state: SqliteState,
    *,
    backup_id: str,
    deletions_from: Path | None = None,
    settings: Any | None = None,
    data_dir: Path | None = None,
    now: datetime | None = None,
    backup_at: datetime | None = None,
) -> AfterRestore:
    """End sessions, replay deletions and token revocations from
    ``deletions_from`` (a state DB file, read only), halt the books at a
    broker and tell each person which API tokens still work. ``backup_at``:
    when the backup was taken."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC)
    out = AfterRestore()
    out.sessions_ended = end_sessions(state, now=stamp)
    if deletions_from is not None:
        out.deletions_replayed = replay_deletions(
            state, deleted_users(deletions_from), data_dir=data_dir, now=stamp
        )
    if _has_column(state, "users", "deletion_due_at"):
        from stonks.accounts.deletion import AccountDeletion

        AccountDeletion(state, clock=lambda: stamp, data_dir=data_dir).carry_over(
            pending_deletions(deletions_from) if deletions_from is not None else None
        )
    out.halted = halt_live_books(state, backup_id=backup_id, settings=settings)
    out.health_halt_id = hold_until_healthy(state, backup_id=backup_id)
    _settle_tokens(state, out, deletions_from, backup_id=backup_id, backup_at=backup_at, now=stamp)
    _log.warning(
        "restore.secured",
        backup_id=backup_id,
        sessions_ended=out.sessions_ended,
        deletions_replayed=len(out.deletions_replayed),
        halted=[h.portfolio_id for h in out.halted],
        tokens_working=out.tokens_working,
        tokens_revoked=out.tokens_revoked,
        people_told=out.people_told,
    )
    return out


def _settle_tokens(
    state: SqliteState,
    out: AfterRestore,
    replaced_state: Path | None,
    *,
    backup_id: str,
    backup_at: datetime | None,
    now: datetime,
) -> None:
    """API tokens (REQ-API-OPS-10): revoke again, count, tell people."""
    if not (_has_table(state, "api_tokens") and _has_table(state, "notification_outbox")):
        return
    replaced = read_replaced_tokens(replaced_state, now=now)
    out.tokens_revoked = revoke_again(state, replaced)
    working = working_tokens(state, now=now)
    out.tokens_working = sum(len(tokens) for tokens in working.values())
    out.people_told = tell_people(
        state, working, replaced, backup_id=backup_id, backup_at=backup_at, now=now
    )


def end_sessions(state: SqliteState, *, now: datetime) -> int:
    """Revoke every open browser session and return how many."""
    if not _has_table(state, "sessions"):
        return 0
    cur = state.execute(
        "UPDATE sessions SET revoked_at = ? WHERE revoked_at IS NULL",
        [now.isoformat(timespec="seconds")],
    )
    return int(cur.rowcount or 0)


def deleted_users(path: Path) -> list[str]:
    """Users the state DB at ``path`` records as deleted, oldest first.
    A missing or unreadable file holds none."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return []
    # A plain connection, held to reads: the set-aside file may still have
    # its WAL beside it, which a read-only open cannot always replay.
    con = sqlite3.connect(path)
    try:
        con.execute("PRAGMA query_only = 1")
        rows = con.execute(
            "SELECT target_id FROM audit_log WHERE action = ? AND target_kind = 'user'"
            " AND target_id IS NOT NULL ORDER BY id",
            [DELETED_ACTION],
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        _log.warning("restore.deletions_unreadable", path=str(path), error=str(exc))
        return []
    finally:
        with contextlib.suppress(sqlite3.Error):
            con.close()
    seen: dict[str, None] = {}
    for (uid,) in rows:
        seen.setdefault(str(uid), None)
    return list(seen)


def pending_deletions(path: Path) -> dict[str, str | None] | None:
    """Each person in the state DB at ``path`` who is not deleted, with the
    day their deletion is due (``None``: nobody asked). ``None`` when the
    file cannot say (missing, unreadable, or older than the columns)."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return None
    con = sqlite3.connect(path)
    try:
        con.execute("PRAGMA query_only = 1")
        rows = con.execute(
            "SELECT id, deletion_due_at FROM users WHERE kind = 'human' AND deleted_at IS NULL"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        _log.warning("restore.pending_deletions_unreadable", path=str(path), error=str(exc))
        return None
    finally:
        with contextlib.suppress(sqlite3.Error):
            con.close()
    return {str(uid): due for uid, due in rows}


def replay_deletions(
    state: SqliteState,
    user_ids: list[str],
    *,
    data_dir: Path | None = None,
    now: datetime,
) -> list[str]:
    """Erase each user again in ``state`` and return the ones erased. A user the
    restored state does not hold, or holds as deleted already, is skipped."""
    from stonks.accounts.erasure import AccountErasure
    from stonks.app.errors import ConflictError, NotFoundError

    erasure = AccountErasure(state, clock=lambda: now, data_dir=data_dir)
    done: list[str] = []
    for uid in user_ids:
        try:
            erasure.erase(uid, actor=RESTORE_ACTOR, by="restore_replay", replay=True)
        except (NotFoundError, ConflictError):
            continue
        done.append(uid)
    return done


def _has_table(state: SqliteState, name: str) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name])
    return bool(rows)


def _has_column(state: SqliteState, table: str, column: str) -> bool:
    return any(r["name"] == column for r in state.sql(f"PRAGMA table_info('{table}')"))
