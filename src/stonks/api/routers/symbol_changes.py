"""Symbol change rows (REQ-UNIV-IDX-9): admins list, add and remove them,
each change with a reason and an audit row."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.symbol_changes import (
    SymbolChangeCreate,
    SymbolChangeDelete,
    SymbolChangeService,
    SymbolChangeView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/symbol-changes",
    tags=["universes"],
    responses=PROBLEM_RESPONSES,
)


def get_symbol_changes(services: ServicesDep) -> SymbolChangeService:
    return SymbolChangeService(services.context)


SymbolChangesDep = Annotated[SymbolChangeService, Depends(get_symbol_changes)]


@router.get(
    "",
    response_model=Page[SymbolChangeView],
    operation_id="listSymbolChanges",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def list_symbol_changes(
    changes: SymbolChangesDep, principal: PrincipalDep, page: PageDep
) -> Page[SymbolChangeView]:
    """Stored rows (vendor and operator), then the bundled seed, one page
    at a time."""
    return page_of(changes.list(principal), page)


@router.post(
    "",
    status_code=201,
    response_model=SymbolChangeView,
    operation_id="addSymbolChange",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def add_symbol_change(
    body: SymbolChangeCreate,
    request: Request,
    changes: SymbolChangesDep,
    principal: PrincipalDep,
) -> SymbolChangeView:
    """Add an operator row with a reason; audited as ``symbol_change.added``."""
    return changes.add(principal, body, ip=client_ip(request))


@router.delete(
    "",
    response_model=SymbolChangeView,
    operation_id="removeSymbolChange",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def remove_symbol_change(
    body: SymbolChangeDelete,
    request: Request,
    changes: SymbolChangesDep,
    principal: PrincipalDep,
) -> SymbolChangeView:
    """Remove a stored row with a reason; audited as ``symbol_change.removed``.
    Bundled rows live in code and are a 404 here."""
    return changes.remove(principal, body, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
