"""The starter set (complexity audit F19): three simple strategies On trial
and a small trading universe, so a fresh install is never empty."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.starter import StarterInstallView, StarterService, StarterView
from stonks.auth import Permission
from stonks.starter import StarterSetId

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/starter",
    tags=["starter"],
    responses=PROBLEM_RESPONSES,
)


@router.get("", response_model=StarterView, operation_id="getStarterSet")
def get_starter_set(
    services: ServicesDep,
    principal: PrincipalDep,
    starter_set: Annotated[StarterSetId, Query(alias="set")] = "us",
) -> StarterView:
    """The starter strategies of a set (``us``, or ``eu`` for funds an EU
    retail client may buy), whether each is registered, the set's trading
    universe and the sets to choose from."""
    return StarterService(services.context).status(principal, starter_set)


@router.post(
    "/install",
    response_model=StarterInstallView,
    operation_id="installStarterSet",
    dependencies=needs(Permission.STRATEGY_TRIAL),
)
def install_starter_set(
    services: ServicesDep,
    principal: PrincipalDep,
    starter_set: Annotated[StarterSetId, Query(alias="set")] = "us",
) -> StarterInstallView:
    """Register the missing starters of the chosen set On trial (never
    approved: they go through the go-live check like any strategy). The
    ``eu`` set holds only funds an EU retail client may buy. An admin's
    install also sets the trading universe when none is configured. Safe
    to call again."""
    return StarterService(services.context).install(principal, starter_set)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
