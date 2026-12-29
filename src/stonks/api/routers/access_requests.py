"""Ask for trader access, and answer those who asked (REQ-UX-ROLE-10).

Granting has no route of its own: an admin makes the person a trader with
``PATCH /api/auth/users/{user_id}``, and the request that waited is marked
granted with it. The person reads where theirs stands on ``GET /api/auth/me``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StringConstraints

from stonks.accounts.access_requests import AccessRequest, RequestStatus
from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES, ProblemDetails
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.access_requests import AccessRequestService
from stonks.app.pagination import Page, page_of
from stonks.app.serialize import UtcText
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/access-requests",
    tags=["people"],
    responses={
        **PROBLEM_RESPONSES,
        429: {"model": ProblemDetails, "description": "Too Many Requests"},
    },
)


class AccessRequestView(BaseModel):
    """The last request for trader access."""

    status: RequestStatus
    sent_at: UtcText
    decided_at: UtcText | None
    #: Why it was declined.
    reason: str | None
    #: From when the person may ask again: a week after ``sent_at``.
    next_at: UtcText


class WaitingRequestView(BaseModel):
    """Someone waiting for an answer."""

    id: int
    user_id: str
    display_name: str
    sent_at: UtcText


class DeclineAccessRequest(BaseModel):
    #: The person reads it in their profile.
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)
    ] = Field(examples=["Please read the risk notice first, then ask again."])


def access_request_view(request: AccessRequest) -> AccessRequestView:
    return AccessRequestView(
        status=request.status,
        sent_at=request.sent_at.isoformat(),
        decided_at=request.decided_at.isoformat() if request.decided_at else None,
        reason=request.reason,
        next_at=request.next_at.isoformat(),
    )


@router.post(
    "",
    status_code=201,
    response_model=AccessRequestView,
    operation_id="requestTraderAccess",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def request_trader_access(
    request: Request, principal: PrincipalDep, services: ServicesDep
) -> AccessRequestView:
    """Ask the admins to make you a trader. Viewers only (409 for anyone who
    can trade already), once a week (429 with ``Retry-After``)."""
    service = AccessRequestService(services.context)
    return access_request_view(service.send(principal, ip=client_ip(request)))


@router.get(
    "",
    response_model=Page[WaitingRequestView],
    operation_id="listAccessRequests",
    dependencies=needs(Permission.USERS_READ),
)
def list_access_requests(
    request: Request, principal: PrincipalDep, services: ServicesDep, page: PageDep
) -> Page[WaitingRequestView]:
    """Who waits for trader access, the oldest request first. To say yes,
    change the person's role. Each call is written to the audit log."""
    waiting = AccessRequestService(services.context).waiting(principal, ip=client_ip(request))
    return page_of(
        [
            WaitingRequestView(
                id=w.id,
                user_id=w.user_id,
                display_name=w.display_name,
                sent_at=w.sent_at.isoformat(),
            )
            for w in waiting
        ],
        page,
    )


@router.post(
    "/{request_id}/decline",
    response_model=AccessRequestView,
    operation_id="declineAccessRequest",
    dependencies=needs(Permission.USERS_SUPPORT),
)
def decline_access_request(
    request_id: int,
    body: DeclineAccessRequest,
    request: Request,
    principal: PrincipalDep,
    services: ServicesDep,
) -> AccessRequestView:
    """Decline a request with a reason. The person is told, and reads the
    reason in their profile. 409 once it was answered."""
    service = AccessRequestService(services.context)
    return access_request_view(
        service.decline(principal, request_id, reason=body.reason, ip=client_ip(request))
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router, "token"),)
