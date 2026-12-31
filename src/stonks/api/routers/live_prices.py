"""The latest prices for the pages (REQ-LEAD-LIVE-5, -8, -9): live where you
may see them, with their age and source, and the last close beside them."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request

from stonks.api.deps import PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.live_prices import (
    LatestPricesView,
    LivePriceAccessView,
    LivePriceAnswerRequest,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/live-prices",
    tags=["live-prices"],
    responses=PROBLEM_RESPONSES,
)


@router.get(
    "",
    response_model=LatestPricesView,
    operation_id="getLatestPrices",
    dependencies=needs(Permission.READ),
)
def get_latest_prices(
    services: ServicesDep,
    principal: PrincipalDep,
    tickers: Annotated[
        str,
        Query(
            min_length=1,
            max_length=8000,
            description="comma-separated instrument ids, at most 200, e.g. AAPL.US,SAP.XETRA",
        ),
    ],
) -> LatestPricesView:
    """The newest price of each ticker you may see, with when and where it
    was made, and the last daily close. ``live`` is null when there is no
    live price for you: the install's stream is for the holder of its data
    key until the vendor agreed in writing, and a broker login's prices are
    for its own person only.

    Ask again every minute while the page is open: in between
    ``GET /api/console/events`` sends you what moves on these tickers. A
    live price never changes a stored close or your figures."""
    return services.live_prices.latest(principal, tickers.split(","))


@router.get(
    "/access",
    response_model=LivePriceAccessView,
    operation_id="getLivePriceAccess",
    dependencies=needs(Permission.SETTINGS_READ),
)
def get_live_price_access(services: ServicesDep, principal: PrincipalDep) -> LivePriceAccessView:
    """Who sees the install's live prices: the holder of the data key, or
    everyone once the vendor's written agreement is recorded. Admins only."""
    return services.live_prices.access(principal)


@router.post(
    "/access",
    response_model=LivePriceAccessView,
    operation_id="recordLivePriceAnswer",
    dependencies=needs(Permission.SETTINGS_MANAGE),
)
def record_live_price_answer(
    body: LivePriceAnswerRequest,
    request: Request,
    services: ServicesDep,
    principal: PrincipalDep,
) -> LivePriceAccessView:
    """Record what the data vendor answered in writing, with its date and
    where it is kept. ``agreed`` opens the live prices to every signed-in
    person. ``refused`` leaves them, or closes them again, to the holder of
    the data key. Admins with a fresh second factor only. Every answer stays
    on record."""
    return services.live_prices.record(principal, body, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
