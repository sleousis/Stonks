"""The signed-in person's own account: quota use, data export and account
deletion (open sign-up, docs/design/open-signup.md 5.11).

Mounted behind :func:`stonks.api.deps.require_token`: every route needs a
principal, even reads on loopback. Export and deletion are allowed while
consent is due (GDPR rights never wait on new terms).
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from stonks.accounts.data_export import ExportInfo
from stonks.api.cookies import clear_session_cookies
from stonks.api.deps import (
    AuthDep,
    PageDep,
    PrincipalDep,
    ServicesDep,
    client_ip,
    needs,
)
from stonks.api.errors import PROBLEM_RESPONSES, ProblemDetails
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.serialize import UtcText
from stonks.auth import Permission

_RESPONSES = {
    **PROBLEM_RESPONSES,
    403: {"model": ProblemDetails, "description": "Forbidden"},
    429: {"model": ProblemDetails, "description": "Too Many Requests"},
}

router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/account", tags=["account"], responses=_RESPONSES
)


class QuotaUseView(BaseModel):
    #: ``lab_jobs_per_day``, ``lab_jobs_running``, ``vendor_credits_per_day``,
    #: ``price_alerts_active``, ``screen_alerts_active``,
    #: ``assistant_messages_per_day`` or ``data_exports_per_day``.
    kind: str
    used: int
    #: Null: no limit (admins have none).
    limit: int | None
    #: The next UTC midnight for daily kinds, else null.
    resets_at: UtcText | None


class ExportView(BaseModel):
    id: str
    status: Literal["queued", "ready", "failed", "expired"]
    created_at: UtcText
    #: The file is offered until then (24 hours).
    expires_at: UtcText
    downloaded_at: UtcText | None
    #: The job that writes the file (follow it on the jobs indicator).
    job_id: str | None
    #: A plain sentence when the export failed.
    error: str | None


class PortfolioBlockerView(BaseModel):
    id: str
    name: str
    stage: str


class StayingPositionView(BaseModel):
    """A position at a broker, as of the last sync."""

    portfolio: str
    symbol: str
    quantity: float


class DeletionCheckView(BaseModel):
    """What stops the account being deleted now (empty and false: nothing)
    and what a deletion leaves alone."""

    portfolios: list[PortfolioBlockerView]
    #: You are the only admin: make someone else an admin first.
    last_admin: bool
    #: These stay at your broker account.
    stays_at_broker: list[StayingPositionView]
    #: Days in which signing in cancels the deletion.
    grace_days: int


class DeleteAccountRequest(BaseModel):
    #: Type ``DELETE``.
    confirm: str = Field(min_length=1, max_length=16)
    #: Your current password.
    password: str = Field(min_length=1, max_length=1024)


def _export_view(info: ExportInfo) -> ExportView:
    return ExportView(
        id=info.id,
        status=info.status,  # type: ignore[arg-type]
        created_at=info.created_at,
        expires_at=info.expires_at,
        downloaded_at=info.downloaded_at,
        job_id=info.job_id,
        error=info.error,
    )


@router.get(
    "/quotas",
    response_model=list[QuotaUseView],
    operation_id="getMyQuotas",
    dependencies=needs(Permission.READ),
)
def my_quotas(principal: PrincipalDep, services: ServicesDep) -> list[QuotaUseView]:
    """Your use today against your limits ("Lab runs today 3 of 20")."""
    return [
        QuotaUseView(kind=q.kind, used=q.used, limit=q.limit, resets_at=q.resets_at)
        for q in services.account.my_quotas(principal)
    ]


@router.post(
    "/exports",
    status_code=202,
    response_model=ExportView,
    operation_id="requestDataExport",
    dependencies=needs(Permission.ACCOUNT_EXPORT),
)
def request_export(request: Request, principal: PrincipalDep, services: ServicesDep) -> ExportView:
    """Start an export of your data (fresh second factor needed, 403
    ``step_up_required`` otherwise). At most one in 24 hours (429 with
    ``Retry-After``). The file is ready when its job ends."""
    return _export_view(services.account.request_export(principal, ip=client_ip(request)))


@router.get(
    "/exports",
    response_model=Page[ExportView],
    operation_id="listDataExports",
    dependencies=needs(Permission.ACCOUNT_EXPORT),
)
def list_exports(principal: PrincipalDep, services: ServicesDep, page: PageDep) -> Page[ExportView]:
    """Your exports, newest first."""
    return page_of([_export_view(e) for e in services.account.list_exports(principal)], page)


@router.get(
    "/exports/{export_id}/download",
    operation_id="downloadDataExport",
    dependencies=needs(Permission.ACCOUNT_EXPORT),
    response_class=FileResponse,
    responses={
        200: {
            "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
            "description": "The zip file",
        }
    },
)
def download_export(
    export_id: str, request: Request, principal: PrincipalDep, services: ServicesDep
) -> FileResponse:
    """The zip of a ready export (409 when it is not ready or expired)."""
    path = services.account.export_file(principal, export_id, ip=client_ip(request))
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"stonks-data-{export_id}.zip",
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/deletion",
    response_model=DeletionCheckView,
    operation_id="checkAccountDeletion",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def deletion_check(principal: PrincipalDep, services: ServicesDep) -> DeletionCheckView:
    """What must change before you can delete your account (live
    portfolios to close, or being the only admin) and the positions that
    stay at your broker."""
    found = services.account.deletion_blockers(principal)
    return DeletionCheckView(
        portfolios=[PortfolioBlockerView(**p) for p in found["portfolios"]],
        last_admin=found["last_admin"],
        stays_at_broker=[StayingPositionView(**p) for p in found["stays_at_broker"]],
        grace_days=found["grace_days"],
    )


@router.delete(
    "",
    status_code=204,
    operation_id="deleteMyAccount",
    dependencies=needs(Permission.ACCOUNT_DELETE),
)
def delete_my_account(
    body: DeleteAccountRequest,
    request: Request,
    response: Response,
    principal: PrincipalDep,
    services: ServicesDep,
    auth: AuthDep,
) -> Response:
    """Delete your account (type ``DELETE`` and your password, fresh second
    factor needed). Your follows go off, working paper orders are cancelled
    and you are signed out everywhere at once. Your personal data is erased
    7 days later unless you sign in before then. 409 ``last_admin`` or
    ``live_portfolio`` when something blocks it."""
    services.account.delete_me(principal, body.confirm, body.password, ip=client_ip(request))
    out = Response(status_code=204)
    clear_session_cookies(out, secure=auth.settings.cookie_secure)
    return out


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router, "token"),)
