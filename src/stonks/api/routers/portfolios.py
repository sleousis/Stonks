"""Your portfolios and your subscriptions (roadmap step S7).

Everything here is about the caller: another user's portfolio or
subscription is a 404, admins included. Holdings live under
``/api/portfolio``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.follow_notes import FollowNotes, follow_notes
from stonks.app.pagination import Page, page_of
from stonks.app.portfolio import (
    PortfolioCreate,
    PortfolioRename,
    PortfolioSummaryView,
    TradingModeView,
)
from stonks.app.subscriptions import SubscribeRequest, SubscriptionUpdate, SubscriptionView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/portfolios",
    tags=["portfolio"],
    responses=PROBLEM_RESPONSES,
)
subscriptions_router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/subscriptions",
    tags=["subscriptions"],
    responses=PROBLEM_RESPONSES,
)

SubscriptionId = Annotated[str, Path(max_length=64)]
PortfolioId = Annotated[str, Path(max_length=64)]


@router.get(
    "",
    response_model=Page[PortfolioSummaryView],
    operation_id="listPortfolios",
    dependencies=needs(Permission.READ),
)
def list_portfolios(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[PortfolioSummaryView]:
    """Your portfolios, oldest first, each marked paper or live. Empty
    for someone who only follows strategies for signals."""
    return page_of(services.portfolio.list_mine(principal), page)


@router.post(
    "",
    status_code=201,
    response_model=PortfolioSummaryView,
    operation_id="createPortfolio",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def create_portfolio(
    body: PortfolioCreate, services: ServicesDep, principal: PrincipalDep
) -> PortfolioSummaryView:
    """Open a new paper portfolio of yours: simulated fills on the Stonks
    ledger, starting from ``initial_cash``. Subscribe strategies to it in
    ``paper`` mode to trade it."""
    return services.portfolio.create(principal, body)


@router.patch(
    "/{portfolio_id}",
    response_model=PortfolioSummaryView,
    operation_id="renamePortfolio",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def rename_portfolio(
    portfolio_id: PortfolioId,
    body: PortfolioRename,
    services: ServicesDep,
    principal: PrincipalDep,
) -> PortfolioSummaryView:
    """Rename one of your portfolios (404 when it isn't yours). A broker
    portfolio needs the trader role."""
    return services.portfolio.rename(principal, portfolio_id, body)


@router.get(
    "/trading-modes",
    response_model=Page[TradingModeView],
    operation_id="listTradingModes",
    dependencies=needs(Permission.READ),
)
def list_trading_modes(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[TradingModeView]:
    """For each of your portfolios: does it trade paper or live money, and
    through which broker."""
    return page_of(services.portfolio.trading_modes(principal), page)


@subscriptions_router.get(
    "",
    response_model=Page[SubscriptionView],
    operation_id="listSubscriptions",
    dependencies=needs(Permission.READ),
)
def list_subscriptions(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[SubscriptionView]:
    """Your subscriptions, with the paper-day count and what still blocks auto."""
    return page_of(services.subscriptions.list(principal), page)


@subscriptions_router.get(
    "/notes",
    response_model=FollowNotes,
    operation_id="getFollowNotes",
    dependencies=needs(Permission.READ),
)
def get_follow_notes(
    services: ServicesDep,
    principal: PrincipalDep,
    strategy_id: Annotated[str, Query(min_length=1, max_length=128)],
) -> FollowNotes:
    """What each of your portfolios does differently with a rule strategy,
    to read before you follow it. Empty when there is nothing to say."""
    return follow_notes(services.context, principal, strategy_id)


@subscriptions_router.post(
    "",
    status_code=201,
    response_model=SubscriptionView,
    operation_id="subscribe",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def subscribe(
    body: SubscribeRequest, services: ServicesDep, principal: PrincipalDep
) -> SubscriptionView:
    """Follow a strategy: ``notify`` (signals only) or ``paper`` on one of
    your portfolios. ``auto`` is never the starting mode (409). Every role
    may follow in notify or paper mode on a simulated portfolio; a broker
    portfolio or ``approve`` needs the trader role."""
    return services.subscriptions.subscribe(principal, body)


@subscriptions_router.patch(
    "/{subscription_id}",
    response_model=SubscriptionView,
    operation_id="updateSubscription",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def update_subscription(
    subscription_id: SubscriptionId,
    body: SubscriptionUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> SubscriptionView:
    """Turn a subscription on or off, or change its mode. Switching to
    ``auto`` needs a second factor from the last few minutes (403
    ``step_up_required``) and a passing checklist, including 20 paper
    trading days (409 ``auto_blocked`` with ``blockers``)."""
    return services.subscriptions.update(principal, subscription_id, body)
