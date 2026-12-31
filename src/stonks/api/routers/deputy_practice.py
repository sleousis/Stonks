"""The deputy's yearly practice (REQ-OPS-ABS-6): an admin arranges it on a
paper portfolio, the deputy stops that portfolio and says what was unclear."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from stonks.api.deps import PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.deputy_practice import (
    ArrangePracticeRequest,
    DeputyPracticeService,
    DeputyPracticeState,
    DeputyPracticesView,
    FinishPracticeRequest,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/deputy-practice",
    tags=["halts"],
    responses=PROBLEM_RESPONSES,
)


def get_practices(services: ServicesDep) -> DeputyPracticeService:
    return DeputyPracticeService(services.context)


PracticesDep = Annotated[DeputyPracticeService, Depends(get_practices)]


@router.get(
    "/history",
    response_model=DeputyPracticesView,
    operation_id="listDeputyPractices",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def list_deputy_practices(service: PracticesDep, principal: PrincipalDep) -> DeputyPracticesView:
    """Every practice, newest first: the day, the seconds from the start to
    the stop and what was unclear."""
    return service.list(principal)


@router.post(
    "/arrange",
    status_code=201,
    response_model=DeputyPracticesView,
    operation_id="arrangeDeputyPractice",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def arrange_deputy_practice(
    body: ArrangePracticeRequest,
    request: Request,
    service: PracticesDep,
    principal: PrincipalDep,
) -> DeputyPracticesView:
    """Ask the deputy to practise on one of your paper portfolios. A
    portfolio that trades real money is refused."""
    return service.arrange(principal, body, ip=client_ip(request))


@router.post(
    "/call-off",
    response_model=DeputyPracticesView,
    operation_id="callOffDeputyPractice",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def call_off_deputy_practice(
    request: Request, service: PracticesDep, principal: PrincipalDep
) -> DeputyPracticesView:
    """End the practice that waits. A stop it already made stays on."""
    return service.call_off(principal, ip=client_ip(request))


@router.get(
    "",
    response_model=DeputyPracticeState,
    operation_id="getDeputyPractice",
    dependencies=needs(Permission.TRADING_STOP),
)
def get_deputy_practice(service: PracticesDep, principal: PrincipalDep) -> DeputyPracticeState:
    """The deputy: whether a practice waits, and how far it is."""
    return service.current(principal)


@router.post(
    "/start",
    response_model=DeputyPracticeState,
    operation_id="startDeputyPractice",
    dependencies=needs(Permission.TRADING_STOP),
)
def start_deputy_practice(
    request: Request, service: PracticesDep, principal: PrincipalDep
) -> DeputyPracticeState:
    """The deputy: begin, which starts the clock. It stops nothing yet."""
    return service.start(principal, ip=client_ip(request))


@router.post(
    "/stop",
    response_model=DeputyPracticeState,
    operation_id="stopDeputyPractice",
    dependencies=needs(Permission.TRADING_STOP),
)
def stop_deputy_practice(
    request: Request, service: PracticesDep, principal: PrincipalDep
) -> DeputyPracticeState:
    """The deputy: stop the practice's paper portfolio, and no other."""
    return service.stop(principal, ip=client_ip(request))


@router.post(
    "/finish",
    response_model=DeputyPracticeState,
    operation_id="finishDeputyPractice",
    dependencies=needs(Permission.TRADING_STOP),
)
def finish_deputy_practice(
    body: FinishPracticeRequest,
    request: Request,
    service: PracticesDep,
    principal: PrincipalDep,
) -> DeputyPracticeState:
    """The deputy: say what was unclear, which ends the practice."""
    return service.finish(principal, body, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
