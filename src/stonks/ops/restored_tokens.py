"""API tokens after a restore (REQ-API-OPS-10).

A backup holds the state DB whole, so token hashes and the audit log come
back as they were. Two things still need care:

- **Revoked tokens.** A token revoked after the backup was taken works
  again in the backup. Every token the replaced state holds as revoked is
  revoked again.
- **People do not know.** Each active person gets one notice in the
  restored app that names the tokens that still work and the ones made
  after the backup, which are gone. It is queued in the restored state, so
  it goes out when the app starts on it. A restore drill sends nothing.
"""

from __future__ import annotations

import contextlib
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.ops.restored_tokens")

#: Token names a notice spells out before it counts the rest, and how much
#: of each, so the notice fits a notification (``notify.events.BODY_MAX``).
_SHOWN = 3
_NAME_MAX = 18

#: ``{user id: [(token id, name)]}``.
TokensByUser = dict[str, list[tuple[str, str]]]


@dataclass(frozen=True)
class ReplacedTokens:
    """What the replaced state knew about tokens that the backup may not."""

    #: ``{token id: when it was revoked}``.
    revoked: dict[str, str] = field(default_factory=dict)
    #: The tokens that worked there.
    live: TokensByUser = field(default_factory=dict)


def read_replaced_tokens(path: Path | None, *, now: datetime) -> ReplacedTokens | None:
    """The tokens of the state DB at ``path`` (read only), ``None`` when it
    is missing or cannot say."""
    if path is None or not Path(path).is_file() or Path(path).stat().st_size == 0:
        return None
    con = sqlite3.connect(path)
    try:
        con.execute("PRAGMA query_only = 1")
        rows = con.execute(
            "SELECT id, user_id, name, revoked_at, expires_at FROM api_tokens"
            " ORDER BY created_at, id"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        _log.warning("restore.tokens_unreadable", path=str(path), error=str(exc))
        return None
    finally:
        with contextlib.suppress(sqlite3.Error):
            con.close()
    out = ReplacedTokens()
    for token_id, user_id, name, revoked_at, expires_at in rows:
        if revoked_at is not None:
            out.revoked[str(token_id)] = str(revoked_at)
        elif not _expired(expires_at, now):
            out.live.setdefault(str(user_id), []).append((str(token_id), str(name)))
    return out


def revoke_again(state: SqliteState, replaced: ReplacedTokens | None) -> int:
    """Revoke each restored token the replaced state had revoked."""
    if replaced is None:
        return 0
    count = 0
    for token_id, revoked_at in replaced.revoked.items():
        cur = state.execute(
            "UPDATE api_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            [revoked_at, token_id],
        )
        count += int(cur.rowcount or 0)
    return count


def working_tokens(state: SqliteState, *, now: datetime) -> TokensByUser:
    """Every token that works in ``state``."""
    out: TokensByUser = {}
    for row in state.sql(
        "SELECT t.id, t.user_id, t.name, t.expires_at FROM api_tokens t"
        " JOIN users u ON u.id = t.user_id"
        " WHERE t.revoked_at IS NULL AND u.status = 'active' AND u.deleted_at IS NULL"
        " ORDER BY t.created_at, t.id"
    ):
        if not _expired(row["expires_at"], now):
            out.setdefault(str(row["user_id"]), []).append((str(row["id"]), str(row["name"])))
    return out


def tell_people(
    state: SqliteState,
    working: TokensByUser,
    replaced: ReplacedTokens | None,
    *,
    backup_id: str,
    backup_at: datetime | None,
    now: datetime,
) -> int:
    """One notice per active person. A failure is logged and never fails
    the restore. Returns how many people got one."""
    people = state.sql(
        "SELECT id FROM users WHERE kind = 'human' AND status = 'active'"
        " AND deleted_at IS NULL ORDER BY id"
    )
    told = 0
    for row in people:
        user_id = str(row["id"])
        mine = working.get(user_id, [])
        kept = {token_id for token_id, _ in mine}
        before = replaced.live.get(user_id, []) if replaced else []
        body = notice_text(
            [name for _, name in mine],
            [name for token_id, name in before if token_id not in kept],
            backup_at=backup_at,
            later_unknown=replaced is None,
        )
        try:
            _publish(state, user_id, body, dedupe_key=f"restore:{backup_id}:{now.isoformat()}")
        except Exception as exc:
            _log.error("restore.notice_failed", user_id=user_id, error=str(exc))
            continue
        told += 1
    return told


def notice_text(
    working: list[str], lost: list[str], *, backup_at: datetime | None, later_unknown: bool
) -> str:
    """The notice's one line. ``later_unknown``: the replaced data is gone,
    so tokens made after the backup cannot be named."""
    parts = ["Sign in again."]
    if working:
        parts.append(f"Still working: {_names(working)}.")
    elif not lost:
        parts.append("You had no API tokens in the backup.")
    if lost:
        parts.append(f"No longer working: {_names(lost)}. Make new ones under Profile.")
    elif later_unknown:
        when = f"{backup_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC" if backup_at else "the backup"
        parts.append(f"An API token made after {when} no longer works.")
    return " ".join(parts)


def _names(names: list[str]) -> str:
    shown = [n if len(n) <= _NAME_MAX else n[: _NAME_MAX - 1] + "…" for n in names[:_SHOWN]]
    rest = len(names) - len(shown)
    return ", ".join(shown) + (f" and {rest} more" if rest else "")


def _publish(state: SqliteState, user_id: str, body: str, *, dedupe_key: str) -> None:
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    configured_router(state).publish(
        Event(
            category="system",
            title="Stonks was restored from a backup",
            body=body,
            audience=Audience.users(user_id),
            dedupe_key=dedupe_key,
            deep_link="/profile",
        )
    )


def _expired(value: Any, now: datetime) -> bool:
    if value is None:
        return False
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return True
    return (at if at.tzinfo else at.replace(tzinfo=UTC)) <= now
