"""The people portal (REQ-ACCT-PPL): what keeps Stonks from working for a
person, and the fixes an admin may start. Admins only.

The answers never hold a position, an order, an amount, a broker account, a
chat or a secret. Changing a role, disabling an account and the resets stay
on ``/api/auth/users``."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from stonks.accounts import Role
from stonks.api.deps import (
    AuthDep,
    PageDep,
    PrincipalDep,
    ServicesDep,
    client_ip,
    get_signup,
    needs,
)
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.people import PeopleService, PersonPage
from stonks.app.serialize import UtcText
from stonks.auth import Permission
from stonks.people.base import Action, Finding, Level
from stonks.people.facts import ConnectionState
from stonks.signup.service import SignupService

router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/people", tags=["people"], responses=PROBLEM_RESPONSES
)


def _people(
    services: ServicesDep, auth: AuthDep, signup: Annotated[SignupService, Depends(get_signup)]
) -> PeopleService:
    return PeopleService(
        services.context, auth=auth, signup=signup, notifications=services.notifications
    )


PeopleDep = Annotated[PeopleService, Depends(_people)]


class AttentionView(BaseModel):
    """A person with something to fix."""

    user_id: str
    problems: int
    #: One of them keeps the person from signing in.
    blocked: bool


class PersonProblemView(BaseModel):
    code: str
    #: ``blocked``: they cannot sign in. ``warning``: something does not
    #: work. ``note``: worth knowing, nothing to fix.
    level: Level
    #: What is wrong, with ``{named}`` values from ``values``.
    text: str
    #: What to do about it, with the same values.
    fix: str
    values: dict[str, str | int]
    #: The fix an admin can start here, if there is one.
    action: Action | None


class SignInView(BaseModel):
    #: ``Firefox on Windows``.
    device: str
    #: ``This computer``, ``Tailscale``, ``Home network`` or ``Internet``.
    place: str
    signed_in_at: UtcText
    last_seen_at: UtcText
    #: Still signed in there.
    signed_in: bool


class FailedJobView(BaseModel):
    id: str
    kind: str
    #: The plain reason.
    error: str | None
    failed_at: UtcText


class ChannelStateView(BaseModel):
    channel: str
    #: Devices or addresses the person has on it now.
    targets: int
    last_sent_at: UtcText | None
    #: Given up on in the last ``window_days`` days.
    failed: int


class ConnectionStateView(BaseModel):
    broker: str
    state: ConnectionState
    last_sync_at: UtcText | None


class PersonView(BaseModel):
    """One person, for troubleshooting. No holdings, amounts or secrets."""

    id: str
    email: str | None
    display_name: str
    role: Role
    status: Literal["active", "disabled"]
    origin: Literal["admin", "self"]
    approval: Literal["pending", "approved"] | None
    mfa_enrolled: bool
    created_at: UtcText
    last_login_at: UtcText | None
    deleted_at: UtcText | None
    #: What keeps Stonks from working for them, the worst first.
    problems: list[PersonProblemView]
    #: Health checks that could not run; the page says so when above 0.
    checks_failed: int
    sign_ins: list[SignInView]
    #: Failed sign-in tries in the last ``window_days`` days.
    failed_tries: int
    failed_jobs: list[FailedJobView]
    channels: list[ChannelStateView]
    connections: list[ConnectionStateView]
    window_days: int


class PersonSignedOutView(BaseModel):
    signed_out: int


class UnlockedView(BaseModel):
    #: Failed tries that no longer count. 0: the person was not locked out.
    cleared: int


class TestSentView(BaseModel):
    #: Devices and addresses it went out to. 0: only the in-app list has it.
    deliveries: int


def _problem(f: Finding) -> PersonProblemView:
    p = f.problem
    return PersonProblemView(
        code=p.code, level=p.level, text=p.text, fix=p.fix, values=dict(f.values), action=p.action
    )


def _view(page: PersonPage) -> PersonView:
    u = page.user
    return PersonView(
        id=u.id,
        email=u.email,
        display_name=u.display_name,
        role=u.role,
        status=u.status,
        origin=u.origin,
        approval=u.approval,
        mfa_enrolled=page.mfa_enrolled,
        created_at=u.created_at,
        last_login_at=u.last_login_at,
        deleted_at=u.deleted_at,
        problems=[_problem(f) for f in page.problems],
        checks_failed=page.checks_failed,
        sign_ins=[SignInView(**s.__dict__) for s in page.sign_ins],
        failed_tries=page.failed_tries,
        failed_jobs=[FailedJobView(**j.__dict__) for j in page.failed_jobs],
        channels=[ChannelStateView(**c.__dict__) for c in page.channels],
        connections=[ConnectionStateView(**c.__dict__) for c in page.connections],
        window_days=page.window_days,
    )


@router.get(
    "",
    response_model=Page[AttentionView],
    operation_id="listPeopleNeedingAttention",
    dependencies=needs(Permission.USERS_READ),
)
def list_people_needing_attention(
    request: Request, principal: PrincipalDep, people: PeopleDep, page: PageDep
) -> Page[AttentionView]:
    """The people with something to fix, those who cannot sign in first.
    Everyone with an account is at ``GET /api/auth/users``. Each call is
    written to the audit log."""
    found = people.attention(principal, ip=client_ip(request))
    return page_of([AttentionView(**a.__dict__) for a in found], page)


@router.get(
    "/{user_id}",
    response_model=PersonView,
    operation_id="openPerson",
    dependencies=needs(Permission.USERS_READ),
)
def open_person(
    user_id: str, request: Request, principal: PrincipalDep, people: PeopleDep
) -> PersonView:
    """One person: what is wrong and how to fix it, their last sign-ins,
    failed jobs, notifications and broker connections. Each call is written
    to the audit log."""
    return _view(people.open(principal, user_id, ip=client_ip(request)))


@router.post(
    "/{user_id}/sign-out",
    response_model=PersonSignedOutView,
    operation_id="signOutPerson",
    dependencies=needs(Permission.USERS_MANAGE),
)
def sign_out_person(
    user_id: str, request: Request, principal: PrincipalDep, auth: AuthDep
) -> PersonSignedOutView:
    """Sign a person out of every browser (fresh second factor needed).
    Their API tokens go on. The person is told."""
    count = auth.sign_out_person(principal, user_id, ip=client_ip(request))
    return PersonSignedOutView(signed_out=count)


@router.post(
    "/{user_id}/unlock",
    response_model=UnlockedView,
    operation_id="unlockPerson",
    dependencies=needs(Permission.USERS_MANAGE),
)
def unlock_person(
    user_id: str, request: Request, principal: PrincipalDep, auth: AuthDep
) -> UnlockedView:
    """Let a person locked out after failed sign-ins try again (fresh
    second factor needed). The person is told."""
    return UnlockedView(cleared=auth.unlock_sign_in(principal, user_id, ip=client_ip(request)))


@router.post(
    "/{user_id}/confirmation-email",
    status_code=204,
    operation_id="resendPersonConfirmation",
    dependencies=needs(Permission.USERS_SUPPORT),
)
def resend_person_confirmation(
    user_id: str,
    request: Request,
    principal: PrincipalDep,
    signup: Annotated[SignupService, Depends(get_signup)],
) -> Response:
    """Send a new link to confirm the email. 409 when there is nothing to
    confirm or this server cannot send email, 429 past the email limit."""
    signup.resend_for(principal, user_id, ip=client_ip(request))
    return Response(status_code=204)


@router.post(
    "/{user_id}/test-notification",
    response_model=TestSentView,
    operation_id="sendPersonTestNotification",
    dependencies=needs(Permission.USERS_SUPPORT),
)
def send_person_test_notification(
    user_id: str, request: Request, principal: PrincipalDep, people: PeopleDep
) -> TestSentView:
    """Send the person a test notification on every channel they turned on.
    One a minute."""
    return TestSentView(deliveries=people.send_test(principal, user_id, ip=client_ip(request)))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router, "token"),)
