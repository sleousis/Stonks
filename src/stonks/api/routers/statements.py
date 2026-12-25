"""The statement audit's flags (BL-36): periods whose statements break an
accounting identity. ``stonks audit statements`` writes them, everyone reads
them, and an admin marks one as reviewed with a reason (REQ-DATA-QUAL-17)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page
from stonks.app.statements import (
    StatementFlagReviewRequest,
    StatementFlagView,
    StatementService,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/statements",
    tags=["statements"],
    responses=PROBLEM_RESPONSES,
)


def get_statements(services: ServicesDep) -> StatementService:
    return StatementService(services.context)


StatementsDep = Annotated[StatementService, Depends(get_statements)]


@router.get("/flags", response_model=Page[StatementFlagView], operation_id="listStatementFlags")
def list_statement_flags(
    statements: StatementsDep,
    page: PageDep,
    ticker: Annotated[str | None, Query(max_length=32)] = None,
    severity: Literal["error", "warning"] | None = None,
    include_reviewed: Annotated[
        bool, Query(description="Also the ones an admin marked as reviewed.")
    ] = False,
) -> Page[StatementFlagView]:
    """Statement periods the audit flagged, by ticker, period and check.
    Lab preflight warns about ``error`` flags in a run's universe, reviewed
    or not."""
    return statements.flags(
        ticker=ticker,
        severity=severity,
        include_reviewed=include_reviewed,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/flags/review",
    response_model=StatementFlagView,
    operation_id="reviewStatementFlag",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def review_statement_flag(
    body: StatementFlagReviewRequest,
    request: Request,
    statements: StatementsDep,
    principal: PrincipalDep,
) -> StatementFlagView:
    """Mark a flag as reviewed, with a reason (admins only, audited as
    ``statement_flag.reviewed``). It leaves the list until its figures
    change, also after the next audit."""
    return statements.review(principal, body, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
