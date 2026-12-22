"""Deposits and withdrawals of your portfolios (roadmap 20.5). Returns are
time and money weighted from them, so a deposit is never profit. Another
person's portfolio is a 404, admins included."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.cash_flows import (
    CashFlowCreate,
    CashFlowReverse,
    CashFlowService,
    CashFlowView,
)
from stonks.app.pagination import Page, page_of
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/portfolios",
    tags=["portfolio"],
    responses=PROBLEM_RESPONSES,
)

PortfolioId = Annotated[str, Path(max_length=64)]


def _service(services: ServicesDep) -> CashFlowService:
    return CashFlowService(services.context)


@router.get(
    "/{portfolio_id}/cash-flows",
    response_model=Page[CashFlowView],
    operation_id="listCashFlows",
)
def list_cash_flows(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[CashFlowView]:
    """Every deposit and withdrawal of one of your portfolios, oldest first:
    recorded ones and those a broker sync brought in."""
    return page_of(_service(services).list(principal, portfolio_id), page)


@router.post(
    "/{portfolio_id}/cash-flows",
    status_code=201,
    response_model=CashFlowView,
    operation_id="recordCashFlow",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def record_cash_flow(
    portfolio_id: PortfolioId, body: CashFlowCreate, services: ServicesDep, principal: PrincipalDep
) -> CashFlowView:
    """Record a deposit or a withdrawal on one of your simulated portfolios.
    It moves the book's cash. Broker books get theirs from the sync."""
    return _service(services).record(principal, portfolio_id, body)


@router.post(
    "/{portfolio_id}/cash-flows/{flow_id}/reverse",
    status_code=201,
    response_model=CashFlowView,
    operation_id="reverseCashFlow",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def reverse_cash_flow(
    portfolio_id: PortfolioId,
    flow_id: int,
    body: CashFlowReverse,
    services: ServicesDep,
    principal: PrincipalDep,
) -> CashFlowView:
    """Correct a deposit or withdrawal recorded by mistake. The first entry
    stays, and a linked entry of today takes its money back out (or in)."""
    return _service(services).reverse(principal, portfolio_id, flow_id, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
