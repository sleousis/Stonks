"""RiskLimitsService: a trader's own risk limits (roadmap 13.8).

The system policy (``[production.risk]``) applies to every book. A trader
may add limits of their own (``users.risk_policy_json``) that tighten every
portfolio they own: the tick merges them with
:func:`stonks.accounts.book.tighter_of`, so a limit can only ever make the
system one stricter (P28). This service reads and replaces them.

- Reading needs ``data.read``, replacing needs ``portfolio.manage``. Both
  act on the caller only.
- Values are validated as a partial ``RiskPolicy`` (bad values and unknown
  keys are a 422). A value looser than the system limit is stored but has no
  effect, and ``ignored`` names it so the console can say so.
- Every change writes an ``audit_log`` row (``user.risk_policy``) with the
  old and new limits and the reason.

A portfolio may carry limits of its own too (REQ-ACCT-PF-6), which tighten
the system and owner limits further for that one book. Its owner reads and
replaces them here; the audit row (``portfolio.risk_policy``) keeps the
reason. What the book may trade (``rules.tradable_scope``) has its own route
and stays when these limits change.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError

from stonks.accounts.book import book_risk, partial_risk_policy, tighter_of
from stonks.accounts.models import AccountsError, NotFound
from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.users import UserRepository
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.reasons import Reason
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.config import RiskPolicy


class RiskLimitsView(BaseModel):
    #: The system policy every book follows.
    system: RiskPolicy
    #: Your own limits: only the fields you set.
    mine: dict[str, Any]
    #: What your portfolios follow: the system policy tightened by yours
    #: (a portfolio's own limits can tighten it further).
    effective: RiskPolicy
    #: Fields you set that are looser than the system, so they change nothing.
    ignored: list[str]


class RiskLimitsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: A partial ``RiskPolicy``: the fields to limit. ``{}`` clears them all.
    limits: dict[str, Any]
    #: Why the limits change, kept on the audit row (REQ-PORT-RULE-21).
    reason: Reason


class PortfolioLimitsView(BaseModel):
    """One portfolio's own limits (REQ-ACCT-PF-6)."""

    portfolio_id: str
    #: The system policy every book follows.
    system: RiskPolicy
    #: The owner's own limits, which tighten every book of theirs.
    owner: dict[str, Any]
    #: This portfolio's own limits: only the fields set. What it may trade
    #: is not here (``/api/portfolios/{id}/trading-scope``).
    mine: dict[str, Any]
    #: What the book follows: the system policy tightened by both.
    effective: RiskPolicy
    #: Fields set here that are no stricter than the system and owner
    #: limits, so they change nothing.
    ignored: list[str]


class PortfolioLimitsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: A partial ``RiskPolicy`` without ``rules``. ``{}`` clears them all.
    limits: dict[str, Any]
    #: Why the limits change, kept on the audit row.
    reason: Reason


#: The part of a portfolio's stored policy its own route manages.
_SCOPE_KEY = "rules"


class RiskLimitsService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def get(self, principal: Principal) -> RiskLimitsView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            try:
                mine = UserRepository(state).risk_policy(self._person(principal))
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
        return self._view(mine)

    def set(self, principal: Principal, body: RiskLimitsUpdate) -> RiskLimitsView:
        require(principal, Permission.PORTFOLIO_MANAGE)
        user_id = self._person(principal)
        try:
            partial_risk_policy(body.limits)
        except PydanticValidationError as exc:
            raise ValidationError(_first_error(exc)) from None
        with self._ctx.state() as state:
            try:
                stored = UserRepository(state).set_risk_policy(
                    user_id, body.limits, actor=principal.actor, reason=body.reason
                )
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
        return self._view(stored)

    # ---- one portfolio's own limits (REQ-ACCT-PF-6) ----------------------------------

    def get_portfolio(self, principal: Principal, portfolio_id: str) -> PortfolioLimitsView:
        require(principal, Permission.READ)
        with self._ctx.state() as state, _portfolio_errors():
            book = PortfolioRepository(state).get(principal.scope, portfolio_id)
            owner = UserRepository(state).risk_policy(book.owner_id)
            return self._portfolio_view(book.id, owner, book.risk_policy)

    def set_portfolio(
        self, principal: Principal, portfolio_id: str, body: PortfolioLimitsUpdate
    ) -> PortfolioLimitsView:
        """Replace the portfolio's own limits. They can only tighten: a
        looser value is kept but changes nothing, and ``ignored`` names it.
        A broker portfolio needs ``portfolio.manage``."""
        require(principal, Permission.PAPER_MANAGE)
        if _SCOPE_KEY in body.limits:
            raise ValidationError(
                "rules: set what a portfolio may trade on its trading scope, not here"
            )
        try:
            partial_risk_policy(body.limits)
        except PydanticValidationError as exc:
            raise ValidationError(_first_error(exc)) from None
        with self._ctx.state() as state, _portfolio_errors(), state.transaction():
            repo = PortfolioRepository(state)
            book = repo.get(principal.scope, portfolio_id)
            if book.kind == "broker":
                require(principal, Permission.PORTFOLIO_MANAGE)
            policy = dict(body.limits)
            if _SCOPE_KEY in book.risk_policy:
                policy[_SCOPE_KEY] = book.risk_policy[_SCOPE_KEY]
            saved = repo.set_risk_policy(principal.scope, portfolio_id, policy, reason=body.reason)
            owner = UserRepository(state).risk_policy(saved.owner_id)
            return self._portfolio_view(saved.id, owner, saved.risk_policy)

    def _portfolio_view(
        self, portfolio_id: str, owner: dict[str, Any], stored: dict[str, Any]
    ) -> PortfolioLimitsView:
        system = self._ctx.settings.production.risk.model_copy(deep=True)
        mine = {k: v for k, v in stored.items() if k != _SCOPE_KEY}
        before = tighter_of(system, owner)
        effective = book_risk(system, owner, stored)
        ignored = sorted(
            k
            for k, v in mine.items()
            if getattr(effective, k) == getattr(before, k)
            and getattr(RiskPolicy.model_validate({k: v}), k) != getattr(before, k)
        )
        return PortfolioLimitsView(
            portfolio_id=portfolio_id,
            system=system,
            owner=owner,
            mine=mine,
            effective=effective,
            ignored=ignored,
        )

    def _view(self, mine: dict[str, Any]) -> RiskLimitsView:
        system = self._ctx.settings.production.risk.model_copy(deep=True)
        effective = tighter_of(system, mine)
        ignored = sorted(
            k
            for k, v in mine.items()
            if getattr(effective, k) == getattr(system, k)
            and getattr(RiskPolicy.model_validate({k: v}), k) != getattr(system, k)
        )
        return RiskLimitsView(system=system, mine=mine, effective=effective, ignored=ignored)

    @staticmethod
    def _person(principal: Principal) -> str:
        if principal.scope.is_service:
            raise ValidationError("risk limits belong to a person, not a service")
        return principal.user_id


@contextmanager
def _portfolio_errors() -> Iterator[None]:
    """Another person's book reads as missing, an archived one refuses."""
    try:
        yield
    except NotFound as exc:
        raise NotFoundError(str(exc)) from None
    except AccountsError as exc:
        raise ConflictError(str(exc)) from None


def _first_error(exc: PydanticValidationError) -> str:
    err = exc.errors()[0]
    where = ".".join(str(p) for p in err.get("loc", ())) or "limits"
    return f"{where}: {err.get('msg', 'invalid value')}"
