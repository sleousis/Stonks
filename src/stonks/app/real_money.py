"""Real-money readiness for the REST API (REQ-ACCT-REG-5, REQ-ACCT-REG-20;
``accounts/real_money.py``). Read only: each person clears the checks
alone, and an admin sees what someone still misses to help them."""

from __future__ import annotations

from pydantic import BaseModel, Field

from stonks.accounts.audit import AuditLog
from stonks.accounts.real_money import RealMoneyStatus, real_money_status
from stonks.app.context import AppContext
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal

__all__ = ["RealMoneyService", "RealMoneyView"]


class RealMoneyView(BaseModel):
    """Where one person stands on the way to real money."""

    user_id: str
    #: Every item still missing, in the order a person fixes them; empty
    #: when real money is open to them.
    blockers: list[str] = Field(default_factory=list)
    unlocked: bool


def _view(status: RealMoneyStatus) -> RealMoneyView:
    return RealMoneyView(
        user_id=status.user_id, blockers=list(status.blockers), unlocked=status.unlocked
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
        """What one person still misses, for an admin who helps them.
        Audited (REQ-ACCT-TEN-7)."""
        require(principal, Permission.USERS_READ)
        with self._ctx.state() as state:
            status = real_money_status(state, user_id, self._versions())
            AuditLog(state).record_admin_read(
                principal.actor, "real_money", target_id=user_id, ip=ip
            )
            return _view(status)
            return _view(real_money_status(state, user_id, self._versions()))
