"""The last uses of each API token (REQ-API-AUTH-20), so a person can spot
a leaked one: an address or a part of the API their script never uses.

The table stays small: :data:`KEEP_USES` rows per token, trimmed in the
write that adds one. A burst from one address to one part of the API is one
use per minute, so a busy script neither writes on every request nor pushes
a stranger's single call out of the list at once.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from stonks.auth.notices import describe_place
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.auth.token_uses")

#: Uses kept (and shown) per token.
KEEP_USES = 20

#: The same address and route group within this long is one use.
MERGE_WITHIN = timedelta(seconds=60)


@dataclass(frozen=True)
class TokenUse:
    used_at: str
    ip: str | None
    #: ``This computer``, ``Tailscale``, ``Home network`` or ``Internet``.
    place: str
    #: The part of the API: ``portfolio`` for ``/api/portfolio/...``.
    route_group: str


def route_group(path: str) -> str:
    """``portfolio`` from ``/api/portfolio/{id}/trades``. Takes the route's
    template, so an id never ends up in the log."""
    parts = [p for p in path.split("/") if p]
    if parts and parts[0] == "api":
        parts = parts[1:]
    return parts[0] if parts else "other"


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def record_use(
    state: SqliteState,
    *,
    token_id: str,
    user_id: str,
    now: datetime,
    ip: str | None,
    group: str,
) -> None:
    """Note one use and trim the older ones. A busy state file is logged,
    never raised: the request itself must not fail over its own log."""
    try:
        seen = state.sql(
            "SELECT 1 FROM api_token_uses WHERE token_id = ? AND ip IS ? AND route_group = ?"
            " AND used_at > ? LIMIT 1",
            [token_id, ip, group, _iso(now - MERGE_WITHIN)],
        )
        if seen:
            return
        with state.transaction():
            state.execute(
                "INSERT INTO api_token_uses (token_id, user_id, used_at, ip, route_group)"
                " VALUES (?, ?, ?, ?, ?)",
                [token_id, user_id, _iso(now), ip, group],
            )
            state.execute(
                "DELETE FROM api_token_uses WHERE token_id = ? AND id NOT IN ("
                "SELECT id FROM api_token_uses WHERE token_id = ? ORDER BY id DESC LIMIT ?)",
                [token_id, token_id, KEEP_USES],
            )
    except sqlite3.OperationalError as exc:
        _log.warning("auth.token_use_not_logged", token_id=token_id, error=str(exc))


def last_uses(state: SqliteState, token_id: str) -> list[TokenUse]:
    """The kept uses of one token, newest first."""
    rows = state.sql(
        "SELECT used_at, ip, route_group FROM api_token_uses WHERE token_id = ?"
        " ORDER BY id DESC LIMIT ?",
        [token_id, KEEP_USES],
    )
    return [
        TokenUse(
            used_at=r["used_at"],
            ip=r["ip"],
            place=describe_place(r["ip"]),
            route_group=r["route_group"],
        )
        for r in rows
    ]
