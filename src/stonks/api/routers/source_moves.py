"""Moving a ticker's daily prices to another source for good
(REQ-DATA-LOSS-6): admins ask, and decide on a move the comparison held."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.source_moves import (
    SourceMoveDecision,
    SourceMoveRequest,
    SourceMoveService,
    SourceMoveView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/source-moves",
    tags=["ingest"],
    responses=PROBLEM_RESPONSES,
)


def get_source_moves(services: ServicesDep) -> SourceMoveService:
    return SourceMoveService(services.context)


SourceMovesDep = Annotated[SourceMoveService, Depends(get_source_moves)]


@router.get(
    "",
    response_model=Page[SourceMoveView],
    operation_id="listSourceMoves",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def list_source_moves(
    moves: SourceMovesDep, principal: PrincipalDep, page: PageDep
) -> Page[SourceMoveView]:
    """Tickers that moved to another price source, or wait to, newest first."""
    return page_of(moves.list(principal), page)


@router.post(
    "",
    status_code=201,
    response_model=SourceMoveView,
    operation_id="requestSourceMove",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def request_source_move(
    body: SourceMoveRequest, request: Request, moves: SourceMovesDep, principal: PrincipalDep
) -> SourceMoveView:
    """Compare the last 60 shared sessions with the new source, then move
    the ticker. When a close differs by over 0.5 percent after adjustments,
    or fewer sessions are shared, the move is held for an admin."""
    return moves.request(principal, body, ip=client_ip(request))


@router.post(
    "/{move_id}/decide",
    response_model=SourceMoveView,
    operation_id="decideSourceMove",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def decide_source_move(
    move_id: int,
    body: SourceMoveDecision,
    request: Request,
    moves: SourceMovesDep,
    principal: PrincipalDep,
) -> SourceMoveView:
    """Approve or refuse a held move, or end an active one."""
    return moves.decide(principal, move_id, body, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
