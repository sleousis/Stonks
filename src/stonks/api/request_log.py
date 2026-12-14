"""One log line, one request id and one metrics entry per request
(REQ-QUAL-OBS-2, REQ-API-OPS-2).

The id is made here, never taken from the client, and returned as
``X-Request-Id``. Every log line written while the request runs carries it
(structlog context), so one id finds them all.

Pure ASGI (not ``BaseHTTPMiddleware``) so streamed responses pass through
untouched. The line has the route template and the path, never headers or
the query string, which may carry credentials, and the caller's user id."""

from __future__ import annotations

import time
import uuid

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.api.deps import LEGACY_CREDENTIAL_FLAG, LEGACY_WARNING
from stonks.app.http_metrics import CONSOLE, UNMATCHED, HttpMetrics
from stonks.logging import get_logger

__all__ = ["REQUEST_ID_HEADER", "RequestLogMiddleware", "route_template"]

REQUEST_ID_HEADER = "X-Request-Id"

_log = get_logger("stonks.api")


def route_template(scope: Scope) -> str:
    """The matched route's path template. The console's files share one
    label, and so do paths no route took, so labels stay bounded."""
    template = getattr(scope.get("route"), "path", "") or ""
    path = str(scope.get("path") or "")
    if path.startswith("/api/") or path == "/api":
        return template if template.startswith("/api/") else UNMATCHED
    return template if template == "/metrics" else CONSOLE


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp, metrics: HttpMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex[:12]
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        started = time.perf_counter()
        status = 500
        stream = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status, stream
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
                stream = any(
                    k.lower() == b"content-type" and v.startswith(b"text/event-stream")
                    for k, v in headers
                )
                headers.append((REQUEST_ID_HEADER.lower().encode(), request_id.encode()))
                if state.get(LEGACY_CREDENTIAL_FLAG):
                    # The shared STONKS_API_TOKEN goes at the next release
                    # (REQ-ACCT-TOK-10): every answer to it says so. A
                    # deprecated route already sent its date, and the header
                    # holds one value (RFC 9745).
                    if not any(key.lower() == b"deprecation" for key, _ in headers):
                        headers.append((b"deprecation", b"true"))
                    headers.append((b"x-stonks-warning", LEGACY_WARNING.encode()))
                message["headers"] = headers
            await send(message)

        try:
            with structlog.contextvars.bound_contextvars(request_id=request_id):
                await self.app(scope, receive, send_wrapper)
        finally:
            seconds = time.perf_counter() - started
            route = route_template(scope)
            method = str(scope.get("method") or "")
            self.metrics.observe(method, route, status, seconds, stream=stream)
            user_id = getattr(state.get("principal"), "user_id", None)
            _log.info(
                "api.request",
                request_id=request_id,
                method=method,
                route=route,
                path=scope.get("path"),
                status=status,
                duration_ms=round(seconds * 1000, 1),
                **({"user_id": user_id} if user_id else {}),
            )
