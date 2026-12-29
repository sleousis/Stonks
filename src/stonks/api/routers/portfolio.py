"""Your portfolio: the book, its snapshots and, for admins, totals across
every trader. Reads take an optional ``portfolio_id`` that must be yours
(404 otherwise); holdings always need a credential, even on loopback."""

from __future__ import annotations

from fastapi import APIRouter, Request

from stonks.api.deps import (
    PageDep,
    PortfolioIdDep,
    PrincipalDep,
    ServicesDep,
    client_ip,
    needs,
)
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page
from stonks.app.portfolio import (
    ConstructionView,
    PortfolioTotalsView,
    PortfolioView,
    SnapshotView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/portfolio",
    tags=["portfolio"],
    responses=PROBLEM_RESPONSES,
)


@router.get("", response_model=PortfolioView, operation_id="getPortfolio")
def get_portfolio(services: ServicesDep, portfolio_id: PortfolioIdDep) -> PortfolioView:
    """Latest snapshot, positions valued at the latest stored closes."""
    return services.portfolio.current(portfolio_id)


@router.get("/snapshots", response_model=Page[SnapshotView], operation_id="listPortfolioSnapshots")
def list_snapshots(
    services: ServicesDep, page: PageDep, portfolio_id: PortfolioIdDep
) -> Page[SnapshotView]:
    return services.portfolio.snapshots(
        limit=page.limit, offset=page.offset, portfolio_id=portfolio_id
    )


@router.get(
    "/construction", response_model=ConstructionView, operation_id="getPortfolioConstruction"
)
def get_construction(services: ServicesDep, portfolio_id: PortfolioIdDep) -> ConstructionView:
    """How the latest trading run built one of your portfolios: the
    constructor, every knob value and the knobs that changed since the run
    before, with old and new value."""
    return services.portfolio.construction(portfolio_id)


@router.get(
    "/totals",
    response_model=PortfolioTotalsView,
    operation_id="getPortfolioTotals",
    dependencies=needs(Permission.PORTFOLIO_TOTALS),
)
def get_totals(
    request: Request, services: ServicesDep, principal: PrincipalDep
) -> PortfolioTotalsView:
    """Admins: cash and value summed across every active portfolio. No
    tickers and no per-person numbers."""
    return services.portfolio.totals(principal, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
