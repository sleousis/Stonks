from __future__ import annotations

from typing import Literal

from fastapi import APIRouter

from stonks.api.deps import CursorPageDep, PortfolioIdDep, ServicesDep
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.order_sync import OrderSyncView
from stonks.app.orders import FillView, OrderView
from stonks.app.pagination import CursorPage

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/orders",
    tags=["orders"],
    responses=PROBLEM_RESPONSES,
)


@router.get("", response_model=CursorPage[OrderView], operation_id="listOrders")
def list_orders(
    services: ServicesDep,
    page: CursorPageDep,
    portfolio_id: PortfolioIdDep,
    tick_id: str | None = None,
    strategy_id: str | None = None,
    ticker: str | None = None,
    status: str | None = None,
    origin: Literal["strategy", "manual"] | None = None,
) -> CursorPage[OrderView]:
    """One portfolio's orders, newest first. Page with ``limit`` and
    ``offset``, or with ``cursor`` (the last page's ``next_cursor``), which
    stays stable while new orders arrive. ``status`` may name several,
    comma separated (``pending,submitted``)."""
    return services.orders.orders(
        tick_id=tick_id,
        strategy_id=strategy_id,
        ticker=ticker,
        status=status,
        origin=origin,
        limit=page.limit,
        offset=page.offset,
        portfolio_id=portfolio_id,
        cursor=page.cursor,
    )


@router.get("/broker-sync", response_model=OrderSyncView, operation_id="getOrderSync")
def get_order_sync(services: ServicesDep, portfolio_id: PortfolioIdDep) -> OrderSyncView:
    """When Stonks last read the broker of this book, whether that is older
    than 15 minutes, and the orders whose state at the broker is not known."""
    return services.orders.broker_sync(portfolio_id)


@router.get("/fills", response_model=CursorPage[FillView], operation_id="listFills")
def list_fills(
    services: ServicesDep,
    page: CursorPageDep,
    portfolio_id: PortfolioIdDep,
    tick_id: str | None = None,
    ticker: str | None = None,
    order_client_id: str | None = None,
) -> CursorPage[FillView]:
    """One portfolio's fills, newest first. Page with ``limit`` and
    ``offset`` or with ``cursor``, like the orders."""
    return services.orders.fills(
        tick_id=tick_id,
        ticker=ticker,
        order_client_id=order_client_id,
        limit=page.limit,
        offset=page.offset,
        portfolio_id=portfolio_id,
        cursor=page.cursor,
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
