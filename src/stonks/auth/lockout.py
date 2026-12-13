"""The sign-in lock: how many failed tries close an account or an address,
and for how long.

One rule, two readers. The sign-in refuses a try while :func:`locked_for`
says so, and the people portal asks :func:`person_locked_for` why a person
cannot get in (REQ-ACCT-PPL-3). An admin lifts a lock by marking the
person's failed tries cleared (:func:`clear`). The rows stay for the record.

Per account there are two counters. Password failures reset on any
success. Second-factor failures reset only on a second-factor success, so a
stolen password can't buy fresh code guesses by logging in again. The third
counter is the address the tries came from.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.auth.settings import AuthSettings
from stonks.store.state import SqliteState

_ACCOUNT = (
    "SELECT created_at FROM login_attempts WHERE email = ? AND success = 0"
    " AND stage = 'password' AND cleared_at IS NULL AND created_at > ? AND id > COALESCE("
    "(SELECT MAX(id) FROM login_attempts WHERE email = ? AND success = 1), 0)"
    " ORDER BY id",
    "SELECT created_at FROM login_attempts WHERE email = ? AND success = 0"
    " AND stage = 'mfa' AND cleared_at IS NULL AND created_at > ? AND id > COALESCE("
    "(SELECT MAX(id) FROM login_attempts WHERE email = ? AND success = 1"
    " AND stage = 'mfa'), 0) ORDER BY id",
)
_ADDRESS = (
    "SELECT created_at FROM login_attempts WHERE ip = ? AND success = 0"
    " AND cleared_at IS NULL AND created_at > ? ORDER BY id"
)


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def locked_for(
    state: SqliteState, settings: AuthSettings, now: datetime, *, email: str, ip: str | None
) -> int | None:
    """Seconds until a try for ``email`` from ``ip`` is allowed, or None
    when it is allowed now."""
    window = timedelta(minutes=settings.failure_window_minutes)
    since = _iso(now - window)
    checks: list[tuple[str, list[str]]] = [(q, [email, since, email]) for q in _ACCOUNT]
    if ip:
        checks.append((_ADDRESS, [ip, since]))
    for query, params in checks:
        rows = state.sql(query, params)
        if len(rows) >= settings.max_failures:
            oldest = datetime.fromisoformat(rows[-settings.max_failures]["created_at"])
            return int((oldest + window - now).total_seconds()) + 1
    return None


def person_locked_for(
    state: SqliteState, settings: AuthSettings, now: datetime, email: str
) -> int | None:
    """Like :func:`locked_for` for a person, whatever device they use: the
    longest lock over their account and the addresses they tried from."""
    since = _iso(now - timedelta(minutes=settings.failure_window_minutes))
    rows = state.sql(
        "SELECT DISTINCT ip FROM login_attempts WHERE email = ? AND success = 0"
        " AND cleared_at IS NULL AND created_at > ?",
        [email, since],
    )
    waits = [locked_for(state, settings, now, email=email, ip=r["ip"]) for r in rows]
    return max((w for w in waits if w is not None), default=None)


def clear(state: SqliteState, settings: AuthSettings, now: datetime, email: str) -> int:
    """Stop the person's recent failed tries from counting. Returns how many."""
    since = _iso(now - timedelta(minutes=settings.failure_window_minutes))
    cur = state.execute(
        "UPDATE login_attempts SET cleared_at = ? WHERE email = ? AND success = 0"
        " AND cleared_at IS NULL AND created_at > ?",
        [_iso(now), email, since],
    )
    return int(cur.rowcount)
