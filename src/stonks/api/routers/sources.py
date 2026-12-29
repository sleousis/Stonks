from __future__ import annotations

from fastapi import APIRouter

from stonks.api.deps import OptionalPrincipalDep, ServicesDep
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.ingest import DataSourceInfo

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/sources",
    tags=["sources"],
    responses=PROBLEM_RESPONSES,
)


@router.get("", response_model=list[DataSourceInfo], operation_id="listDataSources")
def list_sources(services: ServicesDep, principal: OptionalPrincipalDep) -> list[DataSourceInfo]:
    """Data sources an ingest request can name, and whether each is configured.
    ``error_detail`` (why a source failed to load) is for admins only."""
    return services.ingest.sources(principal)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
