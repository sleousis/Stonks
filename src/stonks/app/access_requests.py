"""Trader access requests for every transport (REQ-UX-ROLE-10): a viewer
asks, the admins are told, and the answer shows in the person's profile.
The rules live in :mod:`stonks.accounts.access_requests`."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from stonks.accounts.access_requests import AccessRequest, AccessRequests, WaitingRequest
from stonks.accounts.audit import AuditLog
from stonks.accounts.users import UserRepository
from stonks.app.context import AppContext
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.notify.events import Audience, Event
from stonks.store.state import SqliteState

__all__ = ["AccessRequestService"]

#: Where the admins answer, and where the person reads the answer.
PEOPLE_LINK = "/admin/users"
PROFILE_LINK = "/profile#access"

Publish = Callable[[SqliteState, Event], object]


def _publish(state: SqliteState, event: Event) -> object:
    from stonks.notify.router import configured_router

    return configured_router(state).publish(event)


class AccessRequestService:
    def __init__(
        self,
        context: AppContext,
        *,
        publish: Publish = _publish,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._publish = publish
        self._clock = clock

    def _requests(self, state: SqliteState) -> AccessRequests:
        return AccessRequests(state, clock=self._clock)

    def send(self, principal: Principal, *, ip: str | None = None) -> AccessRequest:
        """Ask to be made a trader. Every admin is told."""
        require(principal, Permission.ACCOUNT_SELF)
        with self._ctx.state() as state:
            request = self._requests(state).send(principal.user_id, actor=principal.actor, ip=ip)
            name = UserRepository(state).get(principal.user_id).display_name
            self._publish(
                state,
                Event(
                    category="system",
                    title="Someone asks for trader access",
                    body=f"{name} can only look for now and asks to trade. Answer on People.",
                    audience=Audience.admins(),
                    dedupe_key=f"access_request:{request.id}:{request.sent_at.isoformat()}",
                    deep_link=PEOPLE_LINK,
                ),
            )
            return request

    def waiting(self, principal: Principal, *, ip: str | None = None) -> list[WaitingRequest]:
        """The requests to answer. Audited like every admin read of people
        (REQ-ACCT-TEN-7)."""
        require(principal, Permission.USERS_READ)
        with self._ctx.state() as state:
            AuditLog(state).record_admin_read(principal.actor, "access_requests", ip=ip)
            return self._requests(state).waiting()

    def decline(
        self, principal: Principal, request_id: int, *, reason: str, ip: str | None = None
    ) -> AccessRequest:
        """Say no with a reason. The person is told. Saying yes is the role
        change on ``/api/auth/users``, which needs a fresh second factor."""
        require(principal, Permission.USERS_SUPPORT)
        with self._ctx.state() as state:
            request = self._requests(state).decline(
                request_id, actor=principal.actor, reason=reason, ip=ip
            )
            self._publish(
                state,
                Event(
                    category="system",
                    title="Your request for trader access was declined",
                    body=request.reason or "",
                    audience=Audience.users(request.user_id),
                    dedupe_key=f"access_request:{request.id}:declined",
                    deep_link=PROFILE_LINK,
                ),
            )
            return request
