"""One audit trail per request (REQ-API-AUTH-15, REQ-QUAL-LIFT-2).

The middleware opens an :class:`~stonks.accounts.credential.AuditTrail`,
:func:`stonks.api.deps._resolve` fills in the caller's credential, and every
``audit_log`` row written while the request runs is stamped with it.

It is also the net under the services: a write that succeeded and left no
audit row of its own gets one ``request.write`` row with the caller, the
route and the path ids. Most writes do have their own row, with the reason
and the old and new values, and then nothing is added.

- A write made with a token (or by the assistant) always counts.
- A write from a browser session counts when its permission is more than
  reading or looking after yourself (:data:`PERSONAL_SCOPES`): marking your
  own notices as read is not worth a permanent row.
- :data:`NOT_WRITES` lists the routes that use POST and change nothing
  worth a row, each with the reason.

The row is written before the answer leaves, on a worker thread. If it
cannot be written the failure is logged and the answer still goes out: the
change already happened.
"""

from __future__ import annotations

from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.accounts.audit import AuditLog
from stonks.accounts.credential import AuditTrail, audit_trail
from stonks.auth.policy import POLICY, Permission
from stonks.auth.principal import ApiScope, Principal
from stonks.logging import get_logger

_log = get_logger("stonks.api.audit_trail")

WRITE_ACTION = "request.write"
TARGET_KIND = "route"

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_COMPUTES = "computes an answer from the body and stores nothing"
_POLL = "a lab worker calls it every few seconds, and its claim and result are on the job"

#: Unsafe routes that get no ``request.write`` row, with the reason.
NOT_WRITES: dict[tuple[str, str], str] = {
    ("POST", "/api/factors/check"): _COMPUTES,
    ("POST", "/api/factors/values"): _COMPUTES,
    ("POST", "/api/insights/together"): _COMPUTES,
    ("POST", "/api/options/payoff"): _COMPUTES,
    ("POST", "/api/orders/manual/plan"): _COMPUTES,
    ("POST", "/api/orders/manual/preview"): _COMPUTES,
    ("POST", "/api/planner/plan"): _COMPUTES,
    ("POST", "/api/portfolios/{portfolio_id}/live/preview"): _COMPUTES,
    ("POST", "/api/screener/run"): _COMPUTES,
    ("POST", "/api/screener/size"): _COMPUTES,
    ("POST", "/api/statement-imports/preview"): _COMPUTES,
    ("POST", "/api/studio/drafts/{draft_id}/validate"): _COMPUTES,
    ("POST", "/api/studio/flow/check"): _COMPUTES,
    ("POST", "/api/studio/spec/validate"): _COMPUTES,
    ("POST", "/api/jobs/{job_id}/stream-token"): "makes a short-lived read token",
    ("POST", "/api/lab/worker/claim"): _POLL,
    ("POST", "/api/lab/worker/jobs/{job_id}/heartbeat"): _POLL,
}

#: A session's write under a permission one of these scopes grants is
#: personal housekeeping, unless the permission also guards more.
PERSONAL_SCOPES = frozenset({ApiScope.READ})


class AuditTrailMiddleware:
    """Pure ASGI, innermost but for the routes: a replayed answer
    (``Idempotency-Key``) is not a second write and gets no row."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # One state dict for the request, so the principal the route
        # resolves is visible here.
        scope.setdefault("state", {})

        with audit_trail(AuditTrail()) as trail:

            async def send_wrapper(message: Message) -> None:
                if message["type"] == "http.response.start" and message["status"] < 400:
                    principal = _unrecorded_write(scope, trail)
                    if principal is not None:
                        await run_in_threadpool(_record, scope, principal)
                await send(message)

            await self.app(scope, receive, send_wrapper)


def _unrecorded_write(scope: Scope, trail: AuditTrail) -> Principal | None:
    """The caller, when this answer is for a write with no row yet."""
    if scope["method"] in _SAFE_METHODS or trail.rows:
        return None
    principal = scope["state"].get("principal")
    if not isinstance(principal, Principal):
        return None
    route = scope.get("route")
    if (scope["method"], getattr(route, "path", "")) in NOT_WRITES:
        return None
    if principal.via == "session" and _personal(route):
        return None
    return principal


def _personal(route: Any) -> bool:
    from stonks.api.deps import declared_permission

    permission: Permission | None = declared_permission(route)
    return permission is None or bool(POLICY[permission].scopes & PERSONAL_SCOPES)


def _record(scope: Scope, principal: Principal) -> None:
    from stonks.api.deps import client_ip

    path = getattr(scope.get("route"), "path", "")
    try:
        with scope["app"].state.services.context.state() as state:
            AuditLog(state).record(
                principal.actor,
                WRITE_ACTION,
                TARGET_KIND,
                f"{scope['method']} {path}",
                details={k: str(v)[:200] for k, v in (scope.get("path_params") or {}).items()},
                ip=client_ip(Request(scope)),
            )
    except Exception as exc:
        _log.error("api.write_audit_failed", path=path, error_type=type(exc).__name__)
