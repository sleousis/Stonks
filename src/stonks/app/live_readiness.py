"""LiveReadinessService: time off and the rehearsals before real money.

- **Time off** (REQ-EXEC-DOWN-6): after Stonks was off for a full trading
  session, a real-money portfolio sends its closes but holds new entries
  (``production.live.downtime``). The owner reads what changed meanwhile
  and confirms, which lets new entries go out again. Reading needs
  ``data.read`` and the portfolio. Confirming needs ``portfolio.trade`` and
  is the owner's own step: real money is the trader's own (decision S10),
  so no admin confirms for them.
- **Rehearsals** (REQ-EXEC-STAGE-7, REQ-EXEC-DOWN-8): after a person
  rehearsed a gateway restart, a forced disconnect, the weekly
  re-authentication, a broker outage or a full session with the PC off,
  Stonks checks the outcome at the broker and records it for the gate to
  live_small (``production.live.rehearsals``). It reads the broker and
  reconciles orders, and never sends an order.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, owned_portfolio
from stonks.accounts.models import Portfolio
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.execution.brokers.base import close_broker
from stonks.production.corporate_actions import actions_reader
from stonks.production.live.downtime import DowntimeError, DowntimeHold, confirm_hold, holds
from stonks.production.live.rehearsals import (
    Rehearsal,
    RehearsalKind,
    record_rehearsal,
    rehearsals,
    verify_rehearsal,
)
from stonks.store.state import SqliteState

__all__ = [
    "DowntimeChangeView",
    "DowntimeHoldView",
    "DowntimeView",
    "LiveReadinessService",
    "RehearsalBody",
    "RehearsalView",
    "RehearsalsView",
]


class DowntimeChangeView(BaseModel):
    """One thing that changed while Stonks was off."""

    #: ``fill``: a fill booked meanwhile (``protective``: a stop sold it);
    #: ``stop_ended``: a stop was cancelled, ran out or was refused.
    kind: Literal["fill", "stop_ended"]
    ticker: str
    side: str
    quantity: float
    price: float | None = None
    protective: bool = False
    #: The stop's end state (``cancelled``, ``expired``, ``rejected``).
    state: str | None = None
    at: str


class DowntimeHoldView(BaseModel):
    id: int
    off_from: UtcDatetime = Field(description="The last sign of life before the time off.")
    off_until: UtcDatetime = Field(description="When Stonks started again.")
    sessions: int = Field(description="Full trading sessions missed.")
    changes: list[DowntimeChangeView]
    opened_at: UtcDatetime
    #: ``None`` while new entries wait for the owner.
    confirmed_at: UtcDatetime | None
    confirmed_by: str | None


class DowntimeView(BaseModel):
    portfolio_id: str
    #: New entries wait for the owner (a hold is not confirmed yet).
    holding: bool
    #: Newest first.
    holds: list[DowntimeHoldView]


class RehearsalCheckView(BaseModel):
    name: str
    ok: bool
    detail: str


class RehearsalView(BaseModel):
    id: int
    kind: RehearsalKind
    ran_at: UtcDatetime
    ran_by: str
    stage: str | None
    passed: bool
    checks: list[RehearsalCheckView]
    note: str | None


class RehearsalsView(BaseModel):
    portfolio_id: str
    #: Newest first.
    items: list[RehearsalView]


class RehearsalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Which rehearsal the person just ran.
    kind: RehearsalKind
    note: str | None = Field(default=None, max_length=500)


def _hold_view(h: DowntimeHold) -> DowntimeHoldView:
    changes = [DowntimeChangeView.model_validate(c) for c in h.changes]
    return DowntimeHoldView(
        id=h.id,
        off_from=h.off_from,
        off_until=h.off_until,
        sessions=h.sessions,
        changes=changes,
        opened_at=h.opened_at,
        confirmed_at=h.confirmed_at,
        confirmed_by=h.confirmed_by,
    )


def _rehearsal_view(r: Rehearsal) -> RehearsalView:
    return RehearsalView(
        id=r.id,
        kind=r.kind,  # type: ignore[arg-type]
        ran_at=r.ran_at,
        ran_by=r.ran_by,
        stage=r.stage,
        passed=r.passed,
        checks=[RehearsalCheckView(name=c.name, ok=c.ok, detail=c.detail) for c in r.checks],
        note=r.note,
    )


class LiveReadinessService:
    def __init__(
        self, context: AppContext, *, brokers: Callable[[Portfolio], Any] | None = None
    ) -> None:
        self._ctx = context
        self._brokers = brokers

    # ---- time off -----------------------------------------------------------------

    def downtime(self, principal: Principal, portfolio_id: str) -> DowntimeView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            found = holds(state, portfolio.id)
        return DowntimeView(
            portfolio_id=portfolio.id,
            holding=any(h.in_force for h in found),
            holds=[_hold_view(h) for h in found],
        )

    def confirm_downtime(
        self, principal: Principal, portfolio_id: str, hold_id: int
    ) -> DowntimeView:
        """The owner read what changed: new entries go out again."""
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            if portfolio.owner_id != principal.user_id:
                raise ConflictError("only the portfolio's owner confirms this")
            try:
                confirm_hold(state, portfolio.id, hold_id, actor=principal.actor)
            except DowntimeError as exc:
                raise ConflictError(str(exc)) from exc
        return self.downtime(principal, portfolio_id)

    # ---- rehearsals ---------------------------------------------------------------

    def rehearsals(self, principal: Principal, portfolio_id: str) -> RehearsalsView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            found = rehearsals(state, portfolio.id)
        return RehearsalsView(portfolio_id=portfolio.id, items=[_rehearsal_view(r) for r in found])

    def record_rehearsal(
        self,
        principal: Principal,
        portfolio_id: str,
        body: RehearsalBody,
        *,
        actor: str | None = None,
    ) -> RehearsalView:
        """Check the outcome of a rehearsal at the broker now and record it,
        passed or failed. Reads the broker, never sends an order."""
        from stonks.production.live.stop_choice import stop_settings_for

        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
        broker = self._broker(portfolio)
        try:
            with self._ctx.state() as state:
                settings_for = stop_settings_for(
                    state, self._ctx.settings.production.risk, portfolio.id
                )
                checks = verify_rehearsal(
                    state,
                    portfolio.id,
                    body.kind,
                    broker,
                    actions_for=actions_reader(self._ctx.lake),
                    settings_for=settings_for,
                    today=today(SYSTEM_CLOCK),
                )
                found = record_rehearsal(
                    state,
                    portfolio.id,
                    body.kind,
                    checks,
                    ran_by=actor or principal.actor,
                    note=body.note,
                )
        finally:
            close_broker(broker)
        return _rehearsal_view(found)

    def _broker(self, portfolio: Portfolio) -> Any:
        if self._brokers is not None:
            return self._brokers(portfolio)
        from stonks.app.manual_orders import api_broker

        try:
            return api_broker(self._ctx, portfolio)
        except Exception:  # an unreachable broker fails the gateway check
            return None

    @staticmethod
    def _portfolio(state: SqliteState, principal: Principal, portfolio_id: str) -> Portfolio:
        try:
            return owned_portfolio(state, principal.scope, portfolio_id)
        except NotFound as exc:
            raise NotFoundError(str(exc)) from exc
