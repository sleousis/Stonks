"""Paper futures of your portfolios (REQ-LEAD-FUT-4): contracts, daily
prices, one paper book per simulated portfolio and the daily roll. Nothing
here sends an order. Another person's portfolio is a 404, admins included."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.futures import (
    FuturesBookOpen,
    FuturesBookView,
    FuturesContractsImport,
    FuturesContractView,
    FuturesHold,
    FuturesPricesImport,
    FuturesRunRequest,
    FuturesRunView,
    FuturesStored,
)
from stonks.app.pagination import Page, page_of
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/futures",
    tags=["futures"],
    responses=PROBLEM_RESPONSES,
)

PortfolioId = Annotated[str, Path(max_length=64)]


@router.get(
    "/contracts", response_model=Page[FuturesContractView], operation_id="listFuturesContracts"
)
def list_contracts(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[FuturesContractView]:
    """The stored contracts, earliest last trade day first, each with what it
    still lacks before it gets a price."""
    return page_of(services.futures.contracts(principal), page)


@router.post(
    "/contracts",
    response_model=FuturesStored,
    operation_id="storeFuturesContracts",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def store_contracts(
    body: FuturesContractsImport, services: ServicesDep, principal: PrincipalDep
) -> FuturesStored:
    """Store or complete contract terms. A field left out keeps its stored value."""
    return services.futures.store_contracts(principal, body)


@router.post(
    "/prices",
    response_model=FuturesStored,
    operation_id="storeFuturesPrices",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def store_prices(
    body: FuturesPricesImport, services: ServicesDep, principal: PrincipalDep
) -> FuturesStored:
    """Store daily closing prices of stored contracts. No data vendor loads
    them, so they come from a file of your own."""
    return services.futures.store_prices(principal, body)


@router.post(
    "/run",
    response_model=FuturesRunView,
    operation_id="runFuturesBooks",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_books(
    services: ServicesDep, principal: PrincipalDep, body: FuturesRunRequest | None = None
) -> FuturesRunView:
    """Mark every paper futures book on the day's closes, and roll or close
    what is due (the scheduler runs this after the close)."""
    return services.futures.run_view(principal, body.as_of if body else None)


@router.get("/books/{portfolio_id}", response_model=FuturesBookView, operation_id="getFuturesBook")
def get_book(
    portfolio_id: PortfolioId, services: ServicesDep, principal: PrincipalDep
) -> FuturesBookView:
    """The paper futures book of one of your portfolios."""
    return services.futures.book(principal, portfolio_id)


@router.post(
    "/books/{portfolio_id}",
    status_code=201,
    response_model=FuturesBookView,
    operation_id="openFuturesBook",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def open_book(
    portfolio_id: PortfolioId,
    body: FuturesBookOpen,
    services: ServicesDep,
    principal: PrincipalDep,
) -> FuturesBookView:
    """Start a paper futures book on one of your simulated portfolios. Its
    paper money is apart from the portfolio's cash and value."""
    return services.futures.open(principal, portfolio_id, body)


@router.put(
    "/books/{portfolio_id}/position",
    response_model=FuturesBookView,
    operation_id="holdFuture",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def hold_future(
    portfolio_id: PortfolioId, body: FuturesHold, services: ServicesDep, principal: PrincipalDep
) -> FuturesBookView:
    """Hold a share of the book in one contract and nothing else, at the
    newest closing price. It is sized by full contract value, never with leverage."""
    return services.futures.hold(principal, portfolio_id, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
