"""Real-money readiness: the account checks and the admin grant
(REQ-ACCT-REG-5, REQ-ACCT-REG-20, Owner S1 and S2).

A self-registered account is a trader at once (paper, the lab, screens).
Real money waits until the person

1. has a verified email,
2. has an authenticator enrolled,
3. has accepted the current terms and risk notice,
4. and holds the real-money grant an admin gives that person.

An account an admin creates gets the grant from that admin
(:meth:`UserRepository.create` records it, and ``user.created`` audits
it): the admin vouched for the person, and every sign-in already needs an
authenticator. Admins hold the grant by their role. Accounts an admin
created before the grant existed were granted by migration
``066_real_money_grant.sql``, so an upgrade changes nothing for people
already trading. Any grant can be revoked.

:func:`real_money_blockers` lists every missing item at once (as the auto
checklist does). :func:`require_real_money` raises
:class:`RealMoneyLocked` with that list. The service layer calls it before
each real-money action: connecting a broker, moving a follow to approve or
auto, placing, approving or raising anything that reaches a live book.
:func:`set_real_money_grant` is the only writer of the grant columns; each
change is audited with its reason, and a revoke pauses the person's approve
and auto follows.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from stonks.accounts.audit import AuditLog, iso_now
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.store.state import SqliteState

__all__ = [
    "ASK_ADMIN",
    "RealMoneyLocked",
    "RealMoneyStatus",
    "real_money_blockers",
    "real_money_status",
    "require_real_money",
    "set_real_money_grant",
]

#: The documents real money needs accepted.
_REAL_MONEY_DOCUMENTS = ("terms", "risk")
#: The sentence every refusal for a missing grant carries (REQ-ACCT-REG-20).
ASK_ADMIN = "ask an admin to allow real money for your account"
#: Shortest reason the audit log accepts for a grant change.
MIN_REASON = 5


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
    granted: bool
    granted_at: str | None
    granted_by: str | None
    blockers: tuple[str, ...]

    @property
    def unlocked(self) -> bool:
        return not self.blockers


def _user_row(state: SqliteState, user_id: str) -> Mapping[str, Any] | None:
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
    state: SqliteState, row: Mapping[str, Any], versions: Mapping[str, int] | None
) -> list[str]:
    if row["kind"] != "human":
        return []
    out: list[str] = []
    if row["status"] != "active" or row["deleted_at"]:
        return ["the account is not active"]
    is_admin = row["role"] == "admin"
    if row["role"] not in ("trader", "admin"):
        out.append("real money needs the trader role")
    self_registered = row["origin"] == "self"
    if self_registered and not row["email_verified_at"]:
        out.append("verify your email address")
    if self_registered and not row["mfa_enrolled_at"]:
        # Every sign-in already needs one (MFA-1); a self-registered account
        # is checked here too so no path around the session skips it.
        out.append("set up an authenticator app")
    # An account an admin created with no legal documents on record is an
    # older account: the terms predate it. Self-registered ones accepted them.
    due = _documents_due(state, row["id"], versions)
    has_any = bool(state.sql("SELECT 1 FROM consents WHERE user_id = ? LIMIT 1", [row["id"]]))
    if due and (self_registered or has_any):
        names = " and ".join("the terms" if d == "terms" else "the risk notice" for d in due)
        out.append(f"accept {names}")
    if not is_admin and not row["real_money_granted_at"]:
        out.append(ASK_ADMIN)
    return out


def real_money_blockers(
    state: SqliteState, user_id: str, versions: Mapping[str, int] | None = None
) -> list[str]:
    """Every item that keeps ``user_id`` from real money (empty: none).
    Service accounts (the tick, the scheduler) are never locked."""
    if user_id.startswith(("svc_", "service:")):
        return []
    row = _user_row(state, user_id)
    if row is None:
        return []  # a service scope or an unknown id: the caller's own checks decide
    return _blockers_for(state, row, versions)


def real_money_status(
    state: SqliteState, user_id: str, versions: Mapping[str, int] | None = None
) -> RealMoneyStatus:
    row = _user_row(state, user_id)
    if row is None:
        raise NotFoundError("this account no longer exists")
    granted = row["role"] == "admin" or bool(row["real_money_granted_at"])
    return RealMoneyStatus(
        user_id=user_id,
        granted=granted,
        granted_at=row["real_money_granted_at"],
        granted_by=row["real_money_granted_by"],
        blockers=tuple(_blockers_for(state, row, versions)),
    )


def require_real_money(
    state: SqliteState, user_id: str, versions: Mapping[str, int] | None = None
) -> None:
    """Raise :class:`RealMoneyLocked` unless ``user_id`` may use real money."""
    blockers = real_money_blockers(state, user_id, versions)
    if blockers:
        raise RealMoneyLocked(blockers)


def set_real_money_grant(
    state: SqliteState,
    user_id: str,
    granted: bool,
    *,
    actor: str,
    reason: str,
    ip: str | None = None,
) -> RealMoneyStatus:
    """Grant or revoke real money for one person, audited with ``reason``.
    The caller checks the permission and the fresh second factor
    (``users.manage`` is a step-up permission). A revoke pauses the
    person's approve and auto follows (paper goes on)."""
    from stonks.accounts.users import UserRepository

    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise ValidationError(f"give a reason of at least {MIN_REASON} characters")
    with state.transaction():
        row = _user_row(state, user_id)
        if row is None or row["kind"] != "human":
            raise NotFoundError("this account no longer exists")
        if row["deleted_at"]:
            raise ConflictError("this account was deleted")
        if granted == bool(row["real_money_granted_at"]):
            return real_money_status(state, user_id)
        if granted:
            state.execute(
                "UPDATE users SET real_money_granted_at = ?, real_money_granted_by = ?"
                " WHERE id = ?",
                [iso_now(), actor.removeprefix("user:"), user_id],
            )
        else:
            state.execute(
                "UPDATE users SET real_money_granted_at = NULL, real_money_granted_by = NULL"
                " WHERE id = ?",
                [user_id],
            )
            UserRepository(state).pause_trading_follows(user_id, "real_money_revoked", actor=actor)
        AuditLog(state).record(
            actor,
            "user.real_money_granted" if granted else "user.real_money_revoked",
            "user",
            user_id,
            details={"reason": reason},
            ip=ip,
        )
    return real_money_status(state, user_id)
