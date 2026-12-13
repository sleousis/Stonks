"""Real-money readiness and the admin grant, for the REST API, MCP and the
CLI (REQ-ACCT-REG-5, REQ-ACCT-REG-20; ``accounts/real_money.py``)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from stonks.accounts.audit import AuditLog
from stonks.accounts.real_money import RealMoneyStatus, real_money_status, set_real_money_grant
from stonks.app.context import AppContext
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal

__all__ = ["RealMoneyGrantRequest", "RealMoneyService", "RealMoneyView"]


class RealMoneyView(BaseModel):
    """Where one person stands on the way to real money."""

    user_id: str
    #: An admin allowed real money for this person (admins always are).
    granted: bool
    granted_at: str | None = None
    #: The admin's user id, ``migration`` or the shell's name.
    granted_by: str | None = None
    #: Every item still missing, in the order a person fixes them; empty
    #: when real money is open to them.
    blockers: list[str] = Field(default_factory=list)
    unlocked: bool


class RealMoneyGrantRequest(BaseModel):
    granted: bool
    #: Why, kept in the audit log.
    reason: str = Field(min_length=5, max_length=500)


def _view(status: RealMoneyStatus) -> RealMoneyView:
    return RealMoneyView(
        user_id=status.user_id,
        granted=status.granted,
        granted_at=status.granted_at,
        granted_by=status.granted_by,
        blockers=list(status.blockers),
        unlocked=status.unlocked,
    )


class RealMoneyService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def _versions(self) -> dict[str, int]:
        return dict(self._ctx.settings.accounts.signup.versions)

    def mine(self, principal: Principal) -> RealMoneyView:
        """The signed-in person's own status (what Going live shows)."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return _view(real_money_status(state, principal.user_id, self._versions()))

    def get(self, principal: Principal, user_id: str, *, ip: str | None = None) -> RealMoneyView:
        """One person's status for an admin, audited (REQ-ACCT-TEN-7)."""
        require(principal, Permission.USERS_READ)
        with self._ctx.state() as state:
            status = real_money_status(state, user_id, self._versions())
            AuditLog(state).record_admin_read(
                principal.actor, "real_money", target_id=user_id, ip=ip
            )
            return _view(status)

    def set(
        self,
        principal: Principal,
        user_id: str,
        body: RealMoneyGrantRequest,
        *,
        ip: str | None = None,
    ) -> RealMoneyView:
        """Grant or revoke (``users.manage``: an admin with a fresh second
        factor). Audited with the reason."""
        require(principal, Permission.USERS_MANAGE)
        with self._ctx.state() as state:
            set_real_money_grant(
                state, user_id, body.granted, actor=principal.actor, reason=body.reason, ip=ip
            )
            return _view(real_money_status(state, user_id, self._versions()))
