"""The sign-in lock: how many failed tries close an account or an address,
and for how long.

One rule, two readers. The sign-in refuses a try while :func:`locked_for`
says so, and the people portal asks :func:`person_locked_for` why a person
cannot get in (REQ-ACCT-PPL-3). An admin lifts a lock by marking the failed
tries cleared (:func:`clear`). The rows stay for the record.

Per account there are two counters. Password failures reset on any
success. Second-factor failures reset only on a second-factor success, so a
stolen password can't buy fresh code guesses by logging in again. The third
counter is the address the tries came from, whoever made them, so one person
can lock another out at a shared address. Failed bearer tokens have a
counter of their own per address (:func:`token_locked_for`) and never lock
a sign-in. An address counts under its :func:`~stonks.auth.client_key.rate_key`,
in every row and every lookup here. A refused try is no failed try, so
:func:`record_refusal` keeps who was refused where, for the portal.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from stonks.auth.client_key import rate_key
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
    " AND stage <> 'token' AND address_cleared_at IS NULL AND created_at > ? ORDER BY id"
)
_TOKEN = (
    "SELECT created_at FROM login_attempts WHERE ip = ? AND success = 0"
    " AND stage = 'token' AND created_at > ? ORDER BY id"
)

#: Refused emails kept per address, so a flood cannot grow the table.
REFUSALS_PER_ADDRESS = 50


@dataclass(frozen=True)
class PersonLock:
    """Why a person cannot sign in right now."""

    seconds: int
    #: Their own account is open. An address they use is locked, maybe by
    #: somebody else's tries.
    address_only: bool


@dataclass(frozen=True)
class Cleared:
    #: Failed tries that stopped counting.
    tries: int
    #: Shared addresses opened again for everyone who uses them.
    addresses: int


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def locked_for(
    state: SqliteState, settings: AuthSettings, now: datetime, *, email: str, ip: str | None
) -> int | None:
    """Seconds until a try for ``email`` from ``ip`` is allowed, or None
    when it is allowed now."""
    since = _since(settings, now)
    checks: list[tuple[str, list[str]]] = [(q, [email, since, email]) for q in _ACCOUNT]
    if key := rate_key(ip):
        checks.append((_ADDRESS, [key, since]))
    for query, params in checks:
        wait = _wait(state, settings, now, query, params)
        if wait is not None:
            return wait
    return None


def token_locked_for(
    state: SqliteState, settings: AuthSettings, now: datetime, *, ip: str
) -> int | None:
    """Seconds until another failed bearer token from ``ip`` is answered as
    such, or None. Same limit and window as a sign-in (REQ-API-AUTH-19)."""
    return _wait(state, settings, now, _TOKEN, [rate_key(ip) or ip, _since(settings, now)])


def _since(settings: AuthSettings, now: datetime) -> str:
    return _iso(now - timedelta(minutes=settings.failure_window_minutes))


def _wait(
    state: SqliteState, settings: AuthSettings, now: datetime, query: str, params: list[str]
) -> int | None:
    """Seconds until the failures ``query`` finds drop under the limit."""
    rows = state.sql(query, params)
    if len(rows) < settings.max_failures:
        return None
    oldest = datetime.fromisoformat(rows[-settings.max_failures]["created_at"])
    window = timedelta(minutes=settings.failure_window_minutes)
    return int((oldest + window - now).total_seconds()) + 1


def record_refusal(
    state: SqliteState, settings: AuthSettings, now: datetime, *, email: str, ip: str | None
) -> None:
    """Remember that ``email`` was refused at ``ip``. Every email is kept the
    same way, known or not, so the answer tells nothing about accounts."""
    key = rate_key(ip)
    if key is None:
        return
    since = _iso(now - timedelta(minutes=settings.failure_window_minutes))
    state.execute("DELETE FROM login_refusals WHERE refused_at <= ?", [since])
    state.execute(
        "INSERT INTO login_refusals (email, ip, refused_at) VALUES (?, ?, ?)"
        " ON CONFLICT(email, ip) DO UPDATE SET refused_at = excluded.refused_at",
        [email, key, _iso(now)],
    )
    state.execute(
        "DELETE FROM login_refusals WHERE ip = ? AND rowid NOT IN"
        " (SELECT rowid FROM login_refusals WHERE ip = ?"
        " ORDER BY refused_at DESC, rowid DESC LIMIT ?)",
        [key, key, REFUSALS_PER_ADDRESS],
    )


def _addresses(state: SqliteState, since: str, email: str) -> list[str]:
    """Where the person failed or was refused in the window. A cleared try
    counts here too: its address can still be locked by other people."""
    rows = state.sql(
        "SELECT ip FROM login_attempts WHERE email = ? AND success = 0"
        " AND ip IS NOT NULL AND created_at > ?"
        " UNION SELECT ip FROM login_refusals WHERE email = ? AND refused_at > ?",
        [email, since, email, since],
    )
    return [r["ip"] for r in rows]


def person_lock(
    state: SqliteState, settings: AuthSettings, now: datetime, email: str
) -> PersonLock | None:
    """Like :func:`locked_for` for a person, whatever device they use: the
    longest lock over their account and the addresses they tried from."""
    since = _iso(now - timedelta(minutes=settings.failure_window_minutes))
    own = locked_for(state, settings, now, email=email, ip=None)
    waits = [own] + [
        locked_for(state, settings, now, email=email, ip=ip)
        for ip in _addresses(state, since, email)
    ]
    longest = max((w for w in waits if w is not None), default=None)
    return None if longest is None else PersonLock(longest, address_only=own is None)


def clear(state: SqliteState, settings: AuthSettings, now: datetime, email: str) -> Cleared:
    """Let the person sign in again: their own recent failed tries stop
    counting, and an address that other people's tries still lock for them is
    opened too. The other people's accounts stay as locked as they were."""
    since = _iso(now - timedelta(minutes=settings.failure_window_minutes))
    stamp = _iso(now)
    addresses = _addresses(state, since, email)
    tries = state.execute(
        "UPDATE login_attempts SET cleared_at = ?, address_cleared_at = ?"
        " WHERE email = ? AND success = 0 AND cleared_at IS NULL AND created_at > ?",
        [stamp, stamp, email, since],
    ).rowcount
    opened = 0
    for ip in addresses:
        if locked_for(state, settings, now, email=email, ip=ip) is None:
            continue
        tries += state.execute(
            "UPDATE login_attempts SET address_cleared_at = ? WHERE ip = ? AND success = 0"
            " AND stage <> 'token' AND address_cleared_at IS NULL AND created_at > ?",
            [stamp, ip, since],
        ).rowcount
        opened += 1
    return Cleared(int(tries), opened)
