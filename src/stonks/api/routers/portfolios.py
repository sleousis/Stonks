"""Your portfolios and your subscriptions (roadmap step S7).

Everything here is about the caller: another user's portfolio or
subscription is a 404, admins included. Holdings live under
``/api/portfolio``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.follow_notes import FollowNotes, follow_notes
from stonks.app.intraday_setup import IntradayPlan, IntradaySetupView
from stonks.app.pagination import Page, page_of
from stonks.app.portfolio import (
    PortfolioCreate,
    PortfolioRename,
    PortfolioStatusUpdate,
    PortfolioSummaryView,
    TradingModeView,
)
from stonks.app.portfolio_access import (
    PortfolioShareCreate,
    PortfolioShareView,
    TradingScopeUpdate,
    TradingScopeView,
)
from stonks.app.portfolio_coins import CoinHandover, PortfolioCoinsUpdate, PortfolioCoinsView
from stonks.app.risk_limits import PortfolioLimitsUpdate, PortfolioLimitsView, RiskLimitsService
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
ShareId = Annotated[str, Path(max_length=64)]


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


@router.delete(
    "/{portfolio_id}",
    status_code=204,
    response_class=Response,
    operation_id="closePortfolio",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def close_portfolio(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Close one of your portfolios: it is archived and stops trading, and
    its orders, fills and snapshots stay for tax and the audit log. A
    second delete answers 204 again. 409 while it still has working
    orders, waiting tickets or a live stage, or when it is the default
    portfolio. A broker portfolio needs the trader role."""
    services.portfolio.close(principal, portfolio_id)
    return Response(status_code=204)


@router.put(
    "/{portfolio_id}/status",
    response_model=PortfolioSummaryView,
    operation_id="setPortfolioStatus",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def set_portfolio_status(
    portfolio_id: PortfolioId,
    body: PortfolioStatusUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> PortfolioSummaryView:
    """Pause, resume or archive one of your portfolios. A paused portfolio
    trades nothing while its broker syncs and values go on. An archived one
    is read-only until it is active again. Leaving active pauses its approve
    and auto follows, and a resume leaves them paused. Needs a ``reason``.
    A broker portfolio needs the trader role."""
    return services.portfolio.set_status(principal, portfolio_id, body)


@router.get(
    "/{portfolio_id}/risk-limits",
    response_model=PortfolioLimitsView,
    operation_id="getPortfolioRiskLimits",
    dependencies=needs(Permission.READ),
)
def get_portfolio_risk_limits(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> PortfolioLimitsView:
    """One of your portfolios' own risk limits, next to the system and
    owner limits and what the book follows."""
    return RiskLimitsService(services.context).get_portfolio(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/risk-limits",
    response_model=PortfolioLimitsView,
    operation_id="setPortfolioRiskLimits",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def set_portfolio_risk_limits(
    portfolio_id: PortfolioId,
    body: PortfolioLimitsUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> PortfolioLimitsView:
    """Replace one of your portfolios' own risk limits (a partial risk
    policy, ``{}`` clears them). They only make the system and owner limits
    stricter: a looser value is listed in ``ignored``. Needs a ``reason``.
    A broker portfolio needs the trader role."""
    return RiskLimitsService(services.context).set_portfolio(principal, portfolio_id, body)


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


@router.get(
    "/{portfolio_id}/trading-scope",
    response_model=TradingScopeView,
    operation_id="getPortfolioTradingScope",
    dependencies=needs(Permission.READ),
)
def get_trading_scope(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> TradingScopeView:
    """The asset classes and markets one of your portfolios may open
    positions in. A null list is no limit."""
    return services.portfolio_access.scope(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/trading-scope",
    response_model=TradingScopeView,
    operation_id="setPortfolioTradingScope",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def set_trading_scope(
    portfolio_id: PortfolioId,
    body: TradingScopeUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> TradingScopeView:
    """Choose what one of your portfolios may open. It holds for strategies,
    orders you place yourself and rebalance plans. Closing a position always
    passes. Needs a ``reason``. A broker portfolio needs the trader role."""
    return services.portfolio_access.set_scope(principal, portfolio_id, body)


@router.get(
    "/{portfolio_id}/coins",
    response_model=PortfolioCoinsView,
    operation_id="getPortfolioCoins",
    dependencies=needs(Permission.READ),
)
def get_coins(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> PortfolioCoinsView:
    """The currency one of your portfolios trades coins in, the exchange
    whose fees they pay, and at a connected exchange every coin the account
    holds, with the part Stonks never sells because it did not buy it."""
    return services.portfolio_coins.view(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/coins",
    response_model=PortfolioCoinsView,
    operation_id="setPortfolioCoins",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def set_coins(
    portfolio_id: PortfolioId,
    body: PortfolioCoinsUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> PortfolioCoinsView:
    """Choose the currency coins trade in and the exchange whose fees they
    pay. 409 for a portfolio at a connected exchange: it follows that one."""
    return services.portfolio_coins.update(principal, portfolio_id, body)


@router.post(
    "/{portfolio_id}/coins/handover",
    response_model=PortfolioCoinsView,
    operation_id="handOverPortfolioCoin",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def hand_over_coin(
    portfolio_id: PortfolioId, body: CoinHandover, services: ServicesDep, principal: PrincipalDep
) -> PortfolioCoinsView:
    """Let the portfolio's strategies manage a coin Stonks did not buy, so
    they may sell it, or take it back. 409 for more than the account holds."""
    return services.portfolio_coins.hand_over(principal, portfolio_id, body)


@router.get(
    "/{portfolio_id}/intraday",
    response_model=IntradaySetupView,
    operation_id="getPortfolioIntraday",
    dependencies=needs(Permission.READ),
)
def get_intraday(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> IntradaySetupView:
    """The intraday strategy on one of your portfolios, the ones you can
    pick, and why it cannot trade during the day (``blocked``), if so."""
    return services.intraday_setup.get(principal, portfolio_id)


@router.put(
    "/{portfolio_id}/intraday",
    response_model=IntradaySetupView,
    operation_id="setPortfolioIntraday",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def set_intraday(
    portfolio_id: PortfolioId, body: IntradayPlan, services: ServicesDep, principal: PrincipalDep
) -> IntradaySetupView:
    """Put an intraday strategy on one of your own paper portfolios, or
    change it. It trades on paper from the next open. While it trades it
    cannot be changed (409)."""
    return services.intraday_setup.save(principal, portfolio_id, body)


@router.delete(
    "/{portfolio_id}/intraday",
    status_code=204,
    response_class=Response,
    operation_id="turnOffPortfolioIntraday",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def turn_off_intraday(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Turn the intraday strategy off from the next open. The set-up stays.
    To stop it while it trades, stop its engine book."""
    services.intraday_setup.turn_off(principal, portfolio_id)
    return Response(status_code=204)


@router.get(
    "/{portfolio_id}/shares",
    response_model=Page[PortfolioShareView],
    operation_id="listPortfolioShares",
    dependencies=needs(Permission.READ),
)
def list_shares(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[PortfolioShareView]:
    """The people who may read the order tickets of one of your portfolios."""
    return page_of(services.portfolio_access.shares(principal, portfolio_id), page)


@router.post(
    "/{portfolio_id}/shares",
    status_code=201,
    response_model=PortfolioShareView,
    operation_id="sharePortfolio",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def share_portfolio(
    portfolio_id: PortfolioId,
    body: PortfolioShareCreate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> PortfolioShareView:
    """Let the person who signs in with this email read the portfolio's
    order tickets. They never approve or reject one. The answer is the same
    whether or not the address has an account."""
    return services.portfolio_access.share(principal, portfolio_id, body)


@router.delete(
    "/{portfolio_id}/shares/{share_id}",
    status_code=204,
    operation_id="unsharePortfolio",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def unshare_portfolio(
    portfolio_id: PortfolioId, share_id: ShareId, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Stop sharing. The person sees the tickets no more from their next request."""
    services.portfolio_access.unshare(principal, portfolio_id, share_id)
    return Response(status_code=204)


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


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(router),
    Mount(subscriptions_router),
)
