"""Portfolio insights (roadmap 15.4): allocation, exposure, P&L over periods,
risk and strategy agreement for one of your portfolios, synced broker
accounts included. ``portfolio_id`` must be yours (404 otherwise, admins
included); admins get totals across every book, never holdings."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request

from stonks.api.deps import PortfolioIdDep, PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.period_query import BenchmarkQuery, PeriodQuery
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.insights import (
    AgreementView,
    BehaviourView,
    InsightsTotalsView,
    InsightsView,
    LookThroughView,
)
from stonks.app.period_report import PeriodReportService, PeriodReportView
from stonks.app.strategy_returns import StrategyReturnsService, StrategyReturnsView
from stonks.app.together import TogetherRequest, TogetherView
from stonks.app.value_change import ValueChangeService, ValueChangeView
from stonks.auth import Permission
from stonks.insights.models import Period

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/insights",
    tags=["insights"],
    responses=PROBLEM_RESPONSES,
)


@router.get("", response_model=InsightsView, operation_id="getInsights")
def get_insights(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    benchmark: BenchmarkQuery = None,
) -> InsightsView:
    """Allocation (asset class, sector, currency, ticker), exposure (gross,
    net, beta), P&L over periods and risk (volatility, drawdown, VaR,
    concentration) of one of your portfolios."""
    return services.insights.insights(portfolio_id, benchmark=benchmark)


@router.get("/agreement", response_model=AgreementView, operation_id="getStrategyAgreement")
def get_agreement(services: ServicesDep, portfolio_id: PortfolioIdDep) -> AgreementView:
    """For each holding, whether every active strategy's latest signal
    agrees or disagrees with it, and why."""
    return services.insights.agreement(portfolio_id)


@router.get("/behaviour", response_model=BehaviourView, operation_id="getBehaviourReport")
def get_behaviour(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    since: Annotated[date | None, Query(description="First day to include, YYYY-MM-DD")] = None,
) -> BehaviourView:
    """How you trade by hand: your manual orders and synced broker trades as
    round trips. P&L by holding time and weekday, win rate, the disposition
    effect, overtrading, revenge trades after a loss, and what trading
    against the active strategies cost."""
    return services.insights.behaviour(portfolio_id, since=since)


@router.get(
    "/period-report",
    response_model=PeriodReportView,
    operation_id="getPeriodReport",
    dependencies=needs(Permission.READ),
)
def get_period_report(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    period: PeriodQuery,
    benchmark: BenchmarkQuery = None,
) -> PeriodReportView:
    """One of your portfolios over one month, quarter or year: TWR and MWR
    with their dates, the benchmark over the same dates, net flows, realised
    and unrealised P&L, fees, dividends and the largest drawdown."""
    return PeriodReportService(services.context).report(portfolio_id, period, benchmark=benchmark)


@router.get(
    "/value-change",
    response_model=ValueChangeView,
    operation_id="getValueChange",
    dependencies=needs(Permission.READ),
)
def get_value_change(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    period: Annotated[
        Period, Query(description="The same periods as pnl in GET /api/insights.")
    ] = "inception",
) -> ValueChangeView:
    """Why the value of one of your portfolios changed over a period: price
    moves, currency, trades, dividends, costs, other cash, deposits and what
    is left over, in total and per holding. The parts add up to the change."""
    return ValueChangeService(services.context).explain(portfolio_id, period)


@router.get(
    "/strategy-returns",
    response_model=StrategyReturnsView,
    operation_id="getStrategyReturns",
    dependencies=needs(Permission.READ),
)
def get_strategy_returns(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    since: Annotated[date | None, Query(description="First day to include, YYYY-MM-DD")] = None,
) -> StrategyReturnsView:
    """Each strategy one of your portfolios follows: its own time-weighted
    return, yearly return (over a year or more), Sharpe ratio and worst
    drop, from what it held from one close to the next."""
    return StrategyReturnsService(services.context).returns(portfolio_id, since=since)


@router.get(
    "/look-through",
    response_model=LookThroughView,
    operation_id="getLookThrough",
    dependencies=needs(Permission.READ),
)
def get_look_through(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    top: Annotated[int, Query(ge=1, le=100, description="Single names to list.")] = 20,
    as_of: Annotated[
        date | None,
        Query(description="Read the holdings lists known on this day (default today)."),
    ] = None,
) -> LookThroughView:
    """Exposure by sector, country and single name with each held fund
    (an ETF) split into what it holds, from the latest holdings lists. Your
    real weight in Apple counts AAPL plus its share of SPY and QQQ."""
    return services.insights.look_through(portfolio_id, top=top, as_of=as_of)


@router.post(
    "/together",
    response_model=TogetherView,
    operation_id="getTogether",
    dependencies=needs(Permission.READ),
)
def get_together(
    body: TogetherRequest, services: ServicesDep, principal: PrincipalDep
) -> TogetherView:
    """Which holdings of one of your portfolios, a watchlist or a typed list
    move together, and which carry the risk: the likeness of their daily
    returns over days they all share, each one's share of the risk next to
    its share of the money, how many independent bets that is, and what a
    basket would change before you buy it. A name with too little history
    has no figure and a reason. It only reads: nothing is ordered."""
    return services.together.read(principal, body)


@router.get(
    "/totals",
    response_model=InsightsTotalsView,
    operation_id="getInsightsTotals",
    dependencies=needs(Permission.PORTFOLIO_TOTALS),
)
def get_totals(
    request: Request, services: ServicesDep, principal: PrincipalDep
) -> InsightsTotalsView:
    """Admins: asset-class allocation and exposure summed over every active
    portfolio. No tickers and no per-person numbers."""
    return services.insights.totals(principal, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
