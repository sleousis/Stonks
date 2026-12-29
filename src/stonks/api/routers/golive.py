from __future__ import annotations

from datetime import date

from fastapi import APIRouter

from stonks.api.deps import OptionalPrincipalDep, ServicesDep
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.golive import GoLiveReport, golive_service

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/strategies",
    tags=["strategies"],
    responses=PROBLEM_RESPONSES,
)


@router.get("/{strategy_id}/golive", response_model=GoLiveReport, operation_id="getGoLiveReport")
def get_golive(
    strategy_id: str,
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    since: date | None = None,
) -> GoLiveReport:
    """Every go-live check of the strategy's paper period against
    ``[golive]`` (same as ``stonks golive check``). Reports only; promotion
    stays a human action. An active strategy's P&L figures come from the
    default book: only its owner and admins see them."""
    return golive_service(services).check(strategy_id, since=since, principal=principal)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
