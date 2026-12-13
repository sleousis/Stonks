"""What one person's page lists. Each reader picks its columns by name, so
a private one (an address, a label, a raw error, a job's parameters) never
leaves the state file (REQ-ACCT-PPL-5 to 8)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from stonks.auth.notices import describe_device, describe_place
from stonks.auth.settings import AuthSettings
from stonks.ingest.redact import redact_secrets
from stonks.notify.channels import Channel
from stonks.store.state import SqliteState

#: The failed jobs the portal shows. The assistant's are chats, so they stay out.
FAILED_JOBS = (
    "status = 'failed' AND substr(kind, 1, 9) != 'assistant'"
    " AND COALESCE(finished_at, created_at) >= ?"
)
_ERROR_MAX = 300

ConnectionState = Literal["working", "not_finished", "failing", "sign_in_expired"]


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def broker_name(provider: str) -> str:
    """The broker's public name ("Interactive Brokers")."""
    from stonks.connections.registry import provider_class

    try:
        return provider_class(provider).display_name
    except Exception:  # a provider this release no longer has
        return provider


@dataclass(frozen=True)
class SignInFact:
    device: str
    place: str
    signed_in_at: str
    last_seen_at: str
    signed_in: bool


def sign_ins(
    state: SqliteState, settings: AuthSettings, now: datetime, user_id: str, *, limit: int
) -> list[SignInFact]:
    """The last finished sign-ins, newest first."""
    idle = _iso(now - timedelta(hours=settings.session_idle_hours))
    rows = state.sql(
        "SELECT created_at, last_seen_at, expires_at, revoked_at, ip, user_agent FROM sessions"
        " WHERE user_id = ? AND mfa_verified_at IS NOT NULL ORDER BY created_at DESC LIMIT ?",
        [user_id, limit],
    )
    return [
        SignInFact(
            device=describe_device(r["user_agent"]),
            place=describe_place(r["ip"]),
            signed_in_at=r["created_at"],
            last_seen_at=r["last_seen_at"],
            signed_in=r["revoked_at"] is None
            and r["expires_at"] > _iso(now)
            and r["last_seen_at"] > idle,
        )
        for r in rows
    ]


def failed_tries(state: SqliteState, email_key: str, since: str) -> int:
    [row] = state.sql(
        "SELECT COUNT(*) AS n FROM login_attempts WHERE email = ? AND success = 0"
        " AND created_at >= ?",
        [email_key, since],
    )
    return int(row["n"])


@dataclass(frozen=True)
class FailedJobFact:
    id: str
    kind: str
    error: str | None
    failed_at: str


def failed_jobs(state: SqliteState, user_id: str, since: str, *, limit: int) -> list[FailedJobFact]:
    rows = state.sql(
        "SELECT id, kind, error, COALESCE(finished_at, created_at) AS failed_at FROM jobs"
        f" WHERE owner_id = ? AND {FAILED_JOBS} ORDER BY failed_at DESC LIMIT ?",
        [user_id, since, limit],
    )
    return [
        FailedJobFact(
            id=r["id"],
            kind=r["kind"],
            error=redact_secrets(r["error"])[:_ERROR_MAX] if r["error"] else None,
            failed_at=r["failed_at"],
        )
        for r in rows
    ]


@dataclass(frozen=True)
class ChannelFact:
    channel: str
    #: Devices or addresses the person has on it now.
    targets: int
    last_sent_at: str | None
    #: Given up on in the window.
    failed: int


def channel_facts(
    state: SqliteState, channels: Mapping[str, Channel], user_id: str, since: str
) -> list[ChannelFact]:
    """Each channel this server sends on, plus any that has a delivery."""
    rows = state.sql(
        "SELECT channel, MAX(sent_at) AS last_sent_at,"
        " SUM(CASE WHEN status = 'dead' AND updated_at >= ? THEN 1 ELSE 0 END) AS failed"
        " FROM notification_deliveries WHERE user_id = ? GROUP BY channel",
        [since, user_id],
    )
    seen = {r["channel"]: r for r in rows}
    out = []
    for name in sorted((set(channels) | set(seen)) - {"log"}):
        row = seen.get(name)
        channel = channels.get(name)
        out.append(
            ChannelFact(
                channel=name,
                targets=len(channel.targets(state, user_id)) if channel else 0,
                last_sent_at=row["last_sent_at"] if row else None,
                failed=int(row["failed"] or 0) if row else 0,
            )
        )
    return out


@dataclass(frozen=True)
class ConnectionFact:
    broker: str
    state: ConnectionState
    last_sync_at: str | None


def connection_facts(state: SqliteState, user_id: str) -> list[ConnectionFact]:
    rows = state.sql(
        "SELECT provider, status, last_sync_status, last_sync_at FROM broker_connections"
        " WHERE user_id = ? ORDER BY created_at, id",
        [user_id],
    )
    out = []
    for r in rows:
        how: ConnectionState = "working"
        if r["status"] == "error":
            how = "sign_in_expired"
        elif r["status"] == "pending":
            how = "not_finished"
        elif r["last_sync_status"] == "error":
            how = "failing"
        out.append(ConnectionFact(broker_name(r["provider"]), how, r["last_sync_at"]))
    return out
