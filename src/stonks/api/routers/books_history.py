"""One portfolio's books history (REQ-BOOKS-AUD-1). Another person's
portfolio is a 404, admins included."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.books_history import BooksEntryView, BooksHistoryService
from stonks.app.pagination import Page
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/portfolios",
    tags=["portfolio"],
    responses=PROBLEM_RESPONSES,
)


@router.get(
    "/{portfolio_id}/books-history",
    response_model=Page[BooksEntryView],
    operation_id="listBooksHistory",
    dependencies=needs(Permission.READ),
)
def list_books_history(
    portfolio_id: Annotated[str, Path(max_length=64)],
    services: ServicesDep,
    principal: PrincipalDep,
    page: PageDep,
) -> Page[BooksEntryView]:
    """Every deposit, withdrawal, correction, tax setting change, lot pick,
    statement import and undo of one of your portfolios, newest first, with
    who, when and the values before and after."""
    owned = services.portfolio.resolve(principal, portfolio_id)
    return BooksHistoryService(services.context).list(owned, limit=page.limit, offset=page.offset)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
