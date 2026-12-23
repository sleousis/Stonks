"""Where the keys are kept (REQ-OPS-ABS-4): a place and who else can reach
it, for admins. Never a key value."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from stonks.api.deps import PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.key_locations import (
    ConfirmKeyLocationsRequest,
    KeyLocationsService,
    KeyLocationsView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/key-locations",
    tags=["key locations"],
    responses=PROBLEM_RESPONSES,
)


def get_key_locations_service(services: ServicesDep) -> KeyLocationsService:
    return KeyLocationsService(services.context)


KeyLocationsDep = Annotated[KeyLocationsService, Depends(get_key_locations_service)]


@router.get(
    "",
    response_model=KeyLocationsView,
    operation_id="getKeyLocations",
    dependencies=needs(Permission.SETTINGS_READ),
)
def get_key_locations(service: KeyLocationsDep, principal: PrincipalDep) -> KeyLocationsView:
    """Where the backup keys, the app's secret keys and the bucket access
    are kept, who else can reach them, and when to confirm it again."""
    return service.get(principal)


@router.post(
    "/confirm",
    response_model=KeyLocationsView,
    operation_id="confirmKeyLocations",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def confirm_key_locations(
    body: ConfirmKeyLocationsRequest,
    request: Request,
    service: KeyLocationsDep,
    principal: PrincipalDep,
) -> KeyLocationsView:
    """Record where each key is kept, as a place in words, and that it is
    true today (audited). Text that looks like a key is refused."""
    return service.confirm(principal, body, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
