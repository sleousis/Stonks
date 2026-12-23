"""The starter set (complexity audit F19): three simple strategies On trial
and a small trading universe, so a fresh install is never empty."""

from __future__ import annotations

from fastapi import APIRouter

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.starter import StarterInstallView, StarterService, StarterView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/starter",
    tags=["starter"],
    responses=PROBLEM_RESPONSES,
)


@router.get("", response_model=StarterView, operation_id="getStarterSet")
def get_starter_set(services: ServicesDep, principal: PrincipalDep) -> StarterView:
    """The starter strategies, whether each is registered, and the starter
    trading universe."""
    return StarterService(services.context).status(principal)


@router.post(
    "/install",
    response_model=StarterInstallView,
    operation_id="installStarterSet",
    dependencies=needs(Permission.STRATEGY_TRIAL),
)
def install_starter_set(services: ServicesDep, principal: PrincipalDep) -> StarterInstallView:
    """Register the missing starters On trial (never approved: they go
    through the go-live check like any strategy). An admin's install also
    sets the trading universe when none is configured. Safe to call again."""
    return StarterService(services.context).install(principal)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
