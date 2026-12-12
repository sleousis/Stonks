"""The ``Deprecation`` and ``Sunset`` headers (REQ-API-CONTRACT-6).

The rows live in :mod:`stonks.app.deprecation`. This middleware adds the
headers to every answer of a deprecated route and to the answer of a request
that sent a deprecated field. It sits closest to the routes, so the route
FastAPI matched is in the scope when the answer starts.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from email.utils import format_datetime
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.app.deprecation import (
    DEPRECATED_FIELDS,
    DEPRECATED_OPERATIONS,
    Deprecation,
    end_request,
    sent_fields,
    start_request,
)


def deprecation_headers(row: Deprecation) -> list[tuple[bytes, bytes]]:
    """``Deprecation`` as an RFC 9745 date (``@`` and Unix seconds),
    ``Sunset`` as an HTTP date (RFC 8594) and a ``Link`` to the successor
    when it is a path."""
    since = int(datetime.combine(row.since, time(), tzinfo=UTC).timestamp())
    sunset = format_datetime(datetime.combine(row.sunset, time(), tzinfo=UTC), usegmt=True)
    headers = [(b"deprecation", f"@{since}".encode()), (b"sunset", sunset.encode())]
    if row.successor.startswith("/"):
        headers.append((b"link", f'<{row.successor}>; rel="successor-version"'.encode()))
    return headers


def _row(scope: Scope) -> Deprecation | None:
    route: Any = scope.get("route")
    operation = getattr(route, "operation_id", None)
    if operation in DEPRECATED_OPERATIONS:
        return DEPRECATED_OPERATIONS[operation]
    for name in sent_fields():
        if name in DEPRECATED_FIELDS:
            return DEPRECATED_FIELDS[name]
    return None


class DeprecationMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                row = _row(scope)
                if row is not None:
                    message = {
                        **message,
                        "headers": [*message.get("headers", []), *deprecation_headers(row)],
                    }
            await send(message)

        token = start_request()
        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            end_request(token)
