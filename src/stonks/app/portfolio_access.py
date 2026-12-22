"""PortfolioAccessService: what one of your portfolios may trade, and who
else may read its order tickets.

- **Scope** (REQ-EXEC-MAN-16): the asset classes and markets the portfolio
  opens positions in, the ``tradable_scope`` risk rule in the portfolio's
  own limits. It holds for every order of the book. Closing always passes.
- **Shares** (REQ-EXEC-TKT-18): the people you let read the tickets
  (:mod:`stonks.accounts.shares`). Adding one answers the same whether or
  not the address has an account.

Another person's portfolio reads as missing (404), admins included. Changing
a broker portfolio needs ``portfolio.manage``, a paper one ``paper.manage``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from stonks.accounts import AccountsError, NotFound, Portfolio, PortfolioRepository
from stonks.accounts.shares import PortfolioShare, PortfolioShareRepository
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.reasons import Reason
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.types import AssetClass
from stonks.production.rules.settings import TradableScopeSettings
from stonks.store.state import SqliteState

#: The rule's key in a portfolio's ``risk_policy_json``.
_RULE = "tradable_scope"

Market = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z0-9]{1,16}$")
]
ShareEmail = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$"
    ),
]


class TradingScopeView(BaseModel):
    portfolio_id: str
    asset_classes: list[AssetClass] | None = Field(
        description="The asset classes the portfolio may open. Null is every one."
    )
    markets: list[str] | None = Field(
        description="The markets it may open, as the code after the dot of a ticker "
        "(US in AAPL.US). Null is every one."
    )


class TradingScopeUpdate(BaseModel):
    """Replaces the scope. A null list is no limit."""

    model_config = ConfigDict(extra="forbid")

    asset_classes: list[AssetClass] | None = Field(default=None, min_length=1)
    markets: list[Market] | None = Field(default=None, min_length=1, max_length=50)
    reason: Reason


class PortfolioShareView(BaseModel):
    id: str
    email: str
    created_at: UtcDatetime


class PortfolioShareCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: ShareEmail = Field(description="The email the person signs in with.")


class PortfolioAccessService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    # ---- what it may trade -----------------------------------------------------------

    def scope(self, principal: Principal, portfolio_id: str) -> TradingScopeView:
        require(principal, Permission.READ)
        with self._ctx.state() as state, _errors():
            return _scope_view(PortfolioRepository(state).get(principal.scope, portfolio_id))

    def set_scope(
        self, principal: Principal, portfolio_id: str, body: TradingScopeUpdate
    ) -> TradingScopeView:
        """Replace the portfolio's asset classes and markets. Its other
        limits stay. The audit row keeps the old and new limits."""
        with self._ctx.state() as state, _errors(), state.transaction():
            book = self._manage(state, principal, portfolio_id)
            policy: dict[str, Any] = dict(book.risk_policy)
            rules: dict[str, Any] = dict(policy.get("rules") or {})
            rules.pop(_RULE, None)
            limits = {
                key: value
                for key, value in (("asset_classes", body.asset_classes), ("markets", body.markets))
                if value is not None
            }
            if limits:
                rules[_RULE] = limits
            if rules:
                policy["rules"] = rules
            else:
                policy.pop("rules", None)
            saved = PortfolioRepository(state).set_risk_policy(
                principal.scope, portfolio_id, policy, reason=body.reason
            )
            return _scope_view(saved)

    # ---- who may read its tickets ------------------------------------------------------

    def shares(self, principal: Principal, portfolio_id: str) -> list[PortfolioShareView]:
        require(principal, Permission.READ)
        with self._ctx.state() as state, _errors():
            rows = PortfolioShareRepository(state).list(principal.scope, portfolio_id)
        return [_share_view(s) for s in rows]

    def share(
        self, principal: Principal, portfolio_id: str, body: PortfolioShareCreate
    ) -> PortfolioShareView:
        with self._ctx.state() as state, _errors():
            self._manage(state, principal, portfolio_id)
            return _share_view(
                PortfolioShareRepository(state).add(principal.scope, portfolio_id, body.email)
            )

    def unshare(self, principal: Principal, portfolio_id: str, share_id: str) -> None:
        with self._ctx.state() as state, _errors():
            self._manage(state, principal, portfolio_id)
            PortfolioShareRepository(state).remove(principal.scope, portfolio_id, share_id)

    @staticmethod
    def _manage(state: SqliteState, principal: Principal, portfolio_id: str) -> Portfolio:
        """The caller's portfolio, when their role may change it."""
        require(principal, Permission.PAPER_MANAGE)
        book = PortfolioRepository(state).get(principal.scope, portfolio_id)
        if book.kind == "broker":
            require(principal, Permission.PORTFOLIO_MANAGE)
        return book


def _scope_view(book: Portfolio) -> TradingScopeView:
    stored = (book.risk_policy.get("rules") or {}).get(_RULE) or {}
    scope = TradableScopeSettings.model_validate(stored)
    return TradingScopeView(
        portfolio_id=book.id,
        asset_classes=None if scope.asset_classes is None else list(scope.asset_classes),
        markets=None if scope.markets is None else list(scope.markets),
    )


def _share_view(share: PortfolioShare) -> PortfolioShareView:
    return PortfolioShareView.model_validate(
        {"id": share.id, "email": share.email, "created_at": share.created_at}
    )


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except NotFound as exc:
        raise NotFoundError(str(exc)) from None
    except AccountsError as exc:
        raise ConflictError(str(exc)) from None
