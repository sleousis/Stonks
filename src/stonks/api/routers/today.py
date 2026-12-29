"""The markets part of the Today page (REQ-UX-TODAY-12 to 15)."""

from __future__ import annotations

from fastapi import APIRouter, Response

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.api.slow_reads import bounded, person
from stonks.app.today_markets import TodayMarketsView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/today",
    tags=["today"],
    responses=PROBLEM_RESPONSES,
)


@router.get(
    "/markets",
    response_model=TodayMarketsView,
    operation_id="getTodayMarkets",
    dependencies=needs(Permission.READ),
)
def get_today_markets(
    services: ServicesDep, response: Response, principal: PrincipalDep
) -> TodayMarketsView:
    """What moved in what you hold and watch, with the dated facts between
    the two closes, whether the exchanges you use are open, a few index
    charts, and the headlines. All of it from stored data: ``missing`` names
    each kind of data that is not there. Display only."""
    return bounded(
        services,
        response,
        "today-markets",
        lambda: services.today_markets.view(principal),
        key=person(principal),
        what="your markets",
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
