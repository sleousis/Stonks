"""Real-money readiness: the checks each trader clears alone
(REQ-ACCT-REG-5, REQ-ACCT-REG-20, Owner S1 and S10).

Real money is each trader's own responsibility, so no admin has a part in
it. A self-registered account is a trader at once (paper, the lab,
screens). Real money waits until the person

1. has a verified email,
2. has an authenticator enrolled,
3. has accepted the current terms and risk notice.

An account an admin created has no email to verify and enrols its
authenticator at the first sign-in. It accepts the terms and the risk
notice too, before its first new real-money step, because the owner's
reason for S10 is that every trader has been warned.

:func:`real_money_blockers` lists every missing item at once (as the auto
checklist does). :func:`require_real_money` raises
:class:`RealMoneyLocked` with that list. The service layer calls it before
each real-money action: connecting a broker, moving a follow to approve or
auto, raising a live stage, placing or approving anything that reaches a
live book. Closing a position, cancelling and stopping never wait on it.

``continuing``: the action goes on with trading the person already does (a
ticket of a running follow, an order in a book that already trades real
money, signing in to a connected broker again). An account an admin created
before the notice was asked for is not interrupted there. Its next new step
asks.

The admin grant of decision S2 is gone (S10). Its columns
(``users.real_money_granted_at``, ``real_money_granted_by``) and its audit
rows stay as history, and nothing reads or writes them. A follow an old
revoke paused stays paused until its owner turns it on again.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from sqlite3 import Row
from typing import Any, ClassVar

from stonks.app.errors import ConflictError, NotFoundError
from stonks.store.state import SqliteState

__all__ = [
    "RealMoneyLocked",
    "RealMoneyStatus",
    "real_money_blockers",
    "real_money_status",
    "require_real_money",
]

#: The documents real money needs accepted.
_REAL_MONEY_DOCUMENTS = ("terms", "risk")


class RealMoneyLocked(ConflictError):
    """Real money is locked for this person. ``blockers`` lists each missing
    item, in the order a person fixes them."""

    code: ClassVar[str] = "real_money_locked"

    def __init__(self, blockers: list[str]) -> None:
        super().__init__("real money is locked: " + "; ".join(blockers))
        self.blockers = list(blockers)

    def problem_extensions(self) -> dict[str, Any]:
        return {"blockers": self.blockers}


@dataclass(frozen=True)
class RealMoneyStatus:
    """Where one person stands on the way to real money."""

    user_id: str
    blockers: tuple[str, ...]

    @property
    def unlocked(self) -> bool:
        return not self.blockers


def _user_row(state: SqliteState, user_id: str) -> Row | None:
    rows = state.sql("SELECT * FROM users WHERE id = ?", [user_id])
    return rows[0] if rows else None


def _documents_due(
    state: SqliteState, user_id: str, versions: Mapping[str, int] | None
) -> list[str]:
    """The real-money documents not accepted. With ``versions``, the
    current version must be accepted; without, any accepted version counts
    (the API already refuses every write while a new version is due)."""
    rows = state.sql(
        "SELECT kind, MAX(version) AS version FROM consents WHERE user_id = ? GROUP BY kind",
        [user_id],
    )
    accepted = {r["kind"]: int(r["version"]) for r in rows}
    due = []
    for kind in _REAL_MONEY_DOCUMENTS:
        have = accepted.get(kind)
        want = int(versions[kind]) if versions and kind in versions else 1
        if have is None or have < want:
            due.append(kind)
    return due


def _blockers_for(
    state: SqliteState, row: Row, versions: Mapping[str, int] | None, *, continuing: bool
) -> list[str]:
    if row["kind"] != "human":
        return []
    out: list[str] = []
    if row["status"] != "active" or row["deleted_at"]:
        return ["the account is not active"]
    if row["role"] not in ("trader", "admin"):
        out.append("real money needs the trader role")
    self_registered = row["origin"] == "self"
    if self_registered and not row["email_verified_at"]:
        out.append("verify your email address")
    if self_registered and not row["mfa_enrolled_at"]:
        # Every sign-in already needs one (MFA-1); a self-registered account
        # is checked here too so no path around the session skips it.
        out.append("set up an authenticator app")
    due = _documents_due(state, row["id"], versions)
    if due and continuing and not self_registered and not _accepted_any(state, row["id"]):
        # Created by an admin before the notice was asked for, and trading
        # already: the next new real-money step asks, this one goes on.
        due = []
    if due:
        names = " and ".join("the terms" if d == "terms" else "the risk notice" for d in due)
        out.append(f"accept {names}")
    return out


def _accepted_any(state: SqliteState, user_id: str) -> bool:
    return bool(state.sql("SELECT 1 FROM consents WHERE user_id = ? LIMIT 1", [user_id]))


def real_money_blockers(
    state: SqliteState,
    user_id: str,
    versions: Mapping[str, int] | None = None,
    *,
    continuing: bool = False,
) -> list[str]:
    """Every item that keeps ``user_id`` from real money (empty: none).
    Service accounts (the tick, the scheduler) are never locked."""
    if user_id.startswith(("svc_", "service:")):
        return []
    row = _user_row(state, user_id)
    if row is None:
        return []  # a service scope or an unknown id: the caller's own checks decide
    return _blockers_for(state, row, versions, continuing=continuing)


def real_money_status(
    state: SqliteState, user_id: str, versions: Mapping[str, int] | None = None
) -> RealMoneyStatus:
    row = _user_row(state, user_id)
    if row is None:
        raise NotFoundError("this account no longer exists")
    return RealMoneyStatus(
        user_id=user_id, blockers=tuple(_blockers_for(state, row, versions, continuing=False))
    )


def require_real_money(
    state: SqliteState,
    user_id: str,
    versions: Mapping[str, int] | None = None,
    *,
    continuing: bool = False,
) -> None:
    """Raise :class:`RealMoneyLocked` unless ``user_id`` may use real money.
    ``continuing``: see the module docstring."""
    blockers = real_money_blockers(state, user_id, versions, continuing=continuing)
    if blockers:
        raise RealMoneyLocked(blockers)
