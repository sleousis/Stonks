"""Make restored state safe to start on (REQ-ACCT-OPS-8, REQ-QUAL-PRIV-4,
REQ-OPS-BAK-18).

A backup is older than the data it replaces. These things in it must not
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
- **Purged chats.** An assistant chat purged after the backup (its
  tombstone is in ``assistant_purges`` of the replaced state) is purged
  again, unless the admin confirms keeping them. The report counts them
  either way (CHAT-PRIV-11).
- **Chat share links.** A link stopped after the backup would open again,
  so every link is closed and its owner makes a new one (CHAT-LIST-9).
- **Sealed records.** The sessions sealed after the backup are gone. The
  restore is written on each record, so they show as a gap and can only
  come back marked rebuilt (:mod:`stonks.records.restores`,
  REQ-LEAD-SEAL-6).

:func:`secure_restored_state` does all of it on the restored state DB.
:func:`stonks.ops.restore.restore_backup` calls it after migrations. A
deploy's snapshot goes through :mod:`stonks.ops.secure_restored`.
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
from stonks.records.restores import note_restore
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
    #: Chats purged after the backup that the backup holds (CHAT-PRIV-11),
    #: and whether the admin chose to keep them.
    purged_chats_back: int = 0
    purged_chats_kept: bool = False
    #: Read-only chat links the backup held, all closed (CHAT-LIST-9).
    share_links_closed: int = 0
    #: Sealed records whose sessions after the backup now show as a gap.
    records_noted: int = 0


def secure_restored_state(
    state: SqliteState,
    *,
    backup_id: str,
    deletions_from: Path | None = None,
    settings: Any | None = None,
    data_dir: Path | None = None,
    now: datetime | None = None,
    backup_at: datetime | None = None,
    keep_purged_chats: bool = False,
) -> AfterRestore:
    """End sessions, replay deletions, token revocations and chat purges
    from ``deletions_from`` (a state DB file, read only), halt the books at
    a broker and tell each person which API tokens still work.
    ``backup_at``: when the backup was taken. ``keep_purged_chats``: the
    admin confirmed bringing purged chats back."""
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
    if deletions_from is not None:
        out.purged_chats_back, out.purged_chats_kept = replay_chat_purges(
            state, purged_chats(deletions_from), keep=keep_purged_chats
        )
    out.share_links_closed = close_share_links(state)
    out.records_noted = note_restore(state, backup_id=backup_id, now=stamp)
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
        purged_chats_back=out.purged_chats_back,
        purged_chats_kept=out.purged_chats_kept,
        share_links_closed=out.share_links_closed,
        records_noted=out.records_noted,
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


def close_share_links(state: SqliteState) -> int:
    """Close every read-only chat link and return how many there were."""
    if not _has_table(state, "assistant_chat_shares"):
        return 0
    return int(state.execute("DELETE FROM assistant_chat_shares").rowcount or 0)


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


def purged_chats(path: Path) -> list[tuple[str, str, str, str]]:
    """The chat purge tombstones ``(conversation, owner, purged_at, counts)``
    the state DB at ``path`` holds. A missing, unreadable or older file holds
    none."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return []
    con = sqlite3.connect(path)
    try:
        con.execute("PRAGMA query_only = 1")
        rows = con.execute(
            "SELECT conversation_id, owner_id, purged_at, counts_json FROM assistant_purges"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        _log.warning("restore.purges_unreadable", path=str(path), error=type(exc).__name__)
        return []
    finally:
        with contextlib.suppress(sqlite3.Error):
            con.close()
    return [(str(c), str(o), str(at), str(n)) for c, o, at, n in rows]


#: Chat ids asked about per query (well under SQLite's parameter limit).
_ID_CHUNK = 500


def replay_chat_purges(
    state: SqliteState, tombstones: list[tuple[str, str, str, str]], *, keep: bool
) -> tuple[int, bool]:
    """Purge again the chats in ``tombstones`` that the restored state holds,
    unless ``keep``. Returns how many came back and whether they were kept.
    The files on disk are not in a backup: only their rows go, and a file
    another chat still uses stays."""
    from stonks.assistant.chat_retention import chat_files

    if not tombstones or not _has_table(state, "assistant_purges"):
        return 0, keep
    ids = [t[0] for t in tombstones]
    back: set[str] = set()
    for start in range(0, len(ids), _ID_CHUNK):
        part = ids[start : start + _ID_CHUNK]
        marks = ", ".join("?" * len(part))
        back.update(
            str(r["id"])
            for r in state.sql(
                f"SELECT id FROM assistant_conversations WHERE id IN ({marks})", part
            )
        )
    if keep or not back:
        return len(back), keep
    with state.transaction():
        for cid, owner, at, counts in tombstones:
            state.execute(
                "INSERT OR IGNORE INTO assistant_purges (conversation_id, owner_id, purged_at,"
                " counts_json) VALUES (?, ?, ?, ?)",
                [cid, owner, at, counts],
            )
            if cid not in back:
                continue
            for file_id in chat_files(state, cid):
                state.execute("DELETE FROM assistant_attachments WHERE id = ?", [file_id])
            state.execute("DELETE FROM assistant_conversations WHERE id = ?", [cid])
    return len(back), False


def _has_table(state: SqliteState, name: str) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name])
    return bool(rows)


def _has_column(state: SqliteState, table: str, column: str) -> bool:
    return any(r["name"] == column for r in state.sql(f"PRAGMA table_info('{table}')"))
