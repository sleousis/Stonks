from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from stonks.api.deps import PageDep, PortfolioIdDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.api.slow_reads import bounded
from stonks.app.intraday_pnl import IntradayPnlService, IntradaySnapshotPage
from stonks.app.pagination import Page
from stonks.app.portfolio_greeks import PortfolioGreeksService, PortfolioGreeksView
from stonks.app.risk_limits import RiskLimitsService, RiskLimitsUpdate, RiskLimitsView
from stonks.app.risk_monitor import RiskMonitorService, RiskSnapshotView, RiskSummaryView
from stonks.auth import Permission
from stonks.config import RiskPolicy

router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/risk", tags=["risk"], responses=PROBLEM_RESPONSES
)


def get_risk_monitor(services: ServicesDep) -> RiskMonitorService:
    return RiskMonitorService(services.context)


RiskMonitorDep = Annotated[RiskMonitorService, Depends(get_risk_monitor)]


@router.get("/policy", response_model=RiskPolicy, operation_id="getRiskPolicy")
def get_risk_policy(services: ServicesDep) -> RiskPolicy:
    """The ``[production.risk]`` limits applied between a strategy's orders
    and the broker."""
    return services.operations.risk_policy()


@router.get("/limits", response_model=RiskLimitsView, operation_id="getMyRiskLimits")
def get_my_risk_limits(services: ServicesDep, principal: PrincipalDep) -> RiskLimitsView:
    """Your own risk limits next to the system policy, and what your
    portfolios follow: the system policy tightened by yours."""
    return RiskLimitsService(services.context).get(principal)


@router.put(
    "/limits",
    response_model=RiskLimitsView,
    operation_id="setMyRiskLimits",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def set_my_risk_limits(
    body: RiskLimitsUpdate, services: ServicesDep, principal: PrincipalDep
) -> RiskLimitsView:
    """Replace your own risk limits (a partial risk policy). They can only
    make the system limits stricter; a looser value is listed in
    ``ignored``. Audited."""
    return RiskLimitsService(services.context).set(principal, body)


@router.get("/live", response_model=RiskSummaryView, operation_id="getLiveRisk")
def get_live_risk(
    services: ServicesDep,
    response: Response,
    monitor: RiskMonitorDep,
    portfolio_id: PortfolioIdDep,
) -> RiskSummaryView:
    """One of your portfolios on its latest tick day: one-day 95% and 99%
    VaR and expected shortfall, the rolling violation ratio and Kupiec test,
    and per strategy sleeve the same plus the alpha-decay check (BL-47)."""
    return bounded(
        services,
        response,
        "live-risk",
        lambda: monitor.latest(portfolio_id),
        key=portfolio_id,
        what="the portfolio risk",
    )


@router.get(
    "/greeks",
    response_model=PortfolioGreeksView,
    operation_id="getPortfolioGreeks",
    dependencies=needs(Permission.READ),
)
def get_portfolio_greeks(
    services: ServicesDep, portfolio_id: PortfolioIdDep
) -> PortfolioGreeksView:
    """The summed option Greeks of one of your portfolios: dollar delta
    (shares included), dollar gamma, vega and theta in its base currency, in
    total and per underlying. Positions that cannot be priced are listed,
    never guessed."""
    return PortfolioGreeksService(services.context).get(portfolio_id)


@router.get(
    "/intraday",
    response_model=IntradaySnapshotPage,
    operation_id="listIntradaySnapshots",
    dependencies=needs(Permission.READ),
)
def list_intraday_snapshots(
    services: ServicesDep,
    page: PageDep,
    portfolio_id: PortfolioIdDep,
    day: Annotated[
        date | None, Query(description="the trading day; default the latest day with rows")
    ] = None,
    strategy_id: Annotated[
        str | None,
        Query(max_length=200, description="one strategy's sleeve; default the whole portfolio"),
    ] = None,
    all_books: Annotated[
        bool, Query(description="every book: the whole portfolio and each sleeve")
    ] = False,
) -> IntradaySnapshotPage:
    """Intraday P&L and risk snapshots of one of your portfolios for one
    day, newest first: realised and unrealised P&L from live marks, fees,
    the drawdown from the day's high, exposure and mark freshness. While
    intraday P&L is turned off, ``note`` says so in one sentence."""
    return IntradayPnlService(services.context).list(
        portfolio_id,
        day=day,
        strategy_id=strategy_id,
        all_books=all_books,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/snapshots", response_model=Page[RiskSnapshotView], operation_id="listRiskSnapshots")
def list_risk_snapshots(
    monitor: RiskMonitorDep,
    page: PageDep,
    portfolio_id: PortfolioIdDep,
    strategy_id: Annotated[
        str | None,
        Query(max_length=200, description="one strategy's sleeve; default the whole portfolio"),
    ] = None,
    since: Annotated[date | None, Query(description="days on or after this one")] = None,
) -> Page[RiskSnapshotView]:
    """Daily risk snapshots of one of your portfolios, newest first."""
    return monitor.history(
        portfolio_id,
        strategy_id=strategy_id,
        since=since,
        limit=page.limit,
        offset=page.offset,
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
