"""The admin audit log (REQ-UX-AUDIT-2): browse, filter and export every
recorded action. Admins only (``audit.read``), and every new search or
export is itself audited (REQ-ACCT-AUD-7).

Two narrow reads for everyone: your own security history
(``/api/audit/me``, REQ-ACCT-AUD-4) and a portfolio's trail for its owner
(``/api/audit/portfolios/{id}``, REQ-ACCT-AUD-5)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from stonks.api.deps import CursorPageDep, PageDep, PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.audit_log import AuditLogService, AuditQuery, AuditRow, SecurityEvent
from stonks.app.pagination import CursorPage, Page
from stonks.app.serialize import UtcText
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/audit",
    tags=["audit"],
    responses=PROBLEM_RESPONSES,
)

_CSV: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "A CSV file with a header row",
        "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
    }
}


class AuditEntryView(BaseModel):
    id: int
    created_at: UtcText
    #: ``user:<id>`` or ``service:<name>``.
    actor: str
    #: The person's name when the actor is a user.
    actor_name: str | None
    action: str
    target_kind: str
    target_id: str | None
    #: The person's or portfolio's name when the object is one.
    target_name: str | None
    portfolio_id: str | None
    portfolio_name: str | None
    ip: str | None
    credential_kind: str | None = Field(
        description="How the actor came in: session, token, legacy (the shared token), "
        "assistant, telegram or cli. Null for old rows, the scheduler and background work."
    )
    credential_id: str | None = Field(
        description="The token id, or the start of the session's stored hash."
    )
    #: The recorded details as JSON text.
    details: str


class SecurityEventView(BaseModel):
    """One row of your own security history."""

    id: int
    created_at: UtcText
    #: The recorded action, such as ``auth.login.password``.
    action: str
    #: ``you``, ``an admin``, ``the system`` or ``someone signed out``.
    by: str
    #: Where it came from in words: ``Tailscale``, ``Home network``, ``Internet``.
    #: Empty, like ``ip`` and ``details``, when an admin did it.
    place: str
    ip: str | None
    #: The recorded details as JSON text.
    details: str


class AuditFacetsView(BaseModel):
    actions: list[str]
    target_kinds: list[str]


def _service(services: ServicesDep) -> AuditLogService:
    return AuditLogService(services.context)


def _query(
    user_id: Annotated[str | None, Query(max_length=64, description="the person")] = None,
    action: Annotated[
        str | None,
        Query(max_length=100, description="an action, or a prefix ending in '.' (auth.)"),
    ] = None,
    target_kind: Annotated[str | None, Query(max_length=64)] = None,
    target_id: Annotated[str | None, Query(max_length=200)] = None,
    since: Annotated[date | None, Query(description="first day, UTC")] = None,
    until: Annotated[date | None, Query(description="last day, UTC")] = None,
) -> AuditQuery:
    return AuditQuery(
        user_id=user_id or None,
        action=action or None,
        target_kind=target_kind or None,
        target_id=target_id or None,
        since=since,
        until=until,
    )


AuditQueryDep = Annotated[AuditQuery, Depends(_query)]


def _view(row: AuditRow) -> AuditEntryView:
    return AuditEntryView(**row.__dict__)


@router.get(
    "",
    response_model=CursorPage[AuditEntryView],
    operation_id="listAuditLog",
    dependencies=needs(Permission.AUDIT_READ),
)
def list_audit_log(
    request: Request,
    principal: PrincipalDep,
    services: ServicesDep,
    page: CursorPageDep,
    query: AuditQueryDep,
) -> CursorPage[AuditEntryView]:
    """Recorded actions, newest first, filtered by person, action, object
    and date. Page with ``limit`` and ``offset``, or with ``cursor``
    (stable while new actions are recorded). The first page of each search
    is itself audited."""
    rows, total, next_cursor = _service(services).search(
        principal,
        query,
        limit=page.limit,
        offset=page.offset,
        cursor=page.cursor,
        ip=client_ip(request),
    )
    return CursorPage[AuditEntryView](
        items=[_view(r) for r in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
        next_cursor=next_cursor,
    )


@router.get(
    "/facets",
    response_model=AuditFacetsView,
    operation_id="getAuditFacets",
    dependencies=needs(Permission.AUDIT_READ),
)
def audit_facets(principal: PrincipalDep, services: ServicesDep) -> AuditFacetsView:
    """The actions and object kinds the log holds, for the filters."""
    facets = _service(services).facets(principal)
    return AuditFacetsView(actions=facets.actions, target_kinds=facets.target_kinds)


@router.get(
    "/export",
    operation_id="exportAuditLog",
    response_class=Response,
    responses=_CSV,
    summary="Audit log as CSV",
    dependencies=needs(Permission.AUDIT_READ),
)
def export_audit_log(
    request: Request,
    principal: PrincipalDep,
    services: ServicesDep,
    query: AuditQueryDep,
) -> Response:
    """The matching rows as CSV, newest first (the same filters as the
    list). The export is itself audited."""
    body = _service(services).export_csv(principal, query, ip=client_ip(request))
    today = datetime.now(UTC).date().isoformat()
    return Response(
        content=body.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="stonks-audit-{today}.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/me",
    response_model=Page[SecurityEventView],
    operation_id="listMySecurityHistory",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def my_security_history(
    principal: PrincipalDep, services: ServicesDep, page: PageDep
) -> Page[SecurityEventView]:
    """Your own sign-ins, sessions, second factor, passkey, token and
    account changes, newest first."""
    rows, total = _service(services).security_history(
        principal, limit=page.limit, offset=page.offset
    )
    return Page[SecurityEventView](
        items=[_event(r) for r in rows], total=total, limit=page.limit, offset=page.offset
    )


@router.get(
    "/portfolios/{portfolio_id}",
    response_model=Page[AuditEntryView],
    operation_id="listPortfolioAudit",
    dependencies=needs(Permission.READ),
)
def portfolio_audit(
    portfolio_id: str, principal: PrincipalDep, services: ServicesDep, page: PageDep
) -> Page[AuditEntryView]:
    """Every recorded change to one of your portfolios, newest first. Only
    the owner may read it."""
    rows, total = _service(services).portfolio_trail(
        principal, portfolio_id, limit=page.limit, offset=page.offset
    )
    return Page[AuditEntryView](
        items=[_view(r) for r in rows], total=total, limit=page.limit, offset=page.offset
    )


def _event(row: SecurityEvent) -> SecurityEventView:
    return SecurityEventView(**row.__dict__)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router, "token"),)
