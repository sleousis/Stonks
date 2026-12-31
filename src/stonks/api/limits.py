"""Request limits: the one safety ceiling and the body caps.

- :class:`RateCeiling` counts every request a credential (one session or
  one token) makes in a sliding minute. Over ``[api]
  rate_ceiling_per_minute`` (600) it answers 429 ``rate_limited`` with
  ``Retry-After``. It only stops a runaway script: there are no per-person
  quotas (REQ-ACCT-SEC-7, REQ-QUAL-SEC-10, REQ-API-WRITE-9).
- :class:`BodyLimitMiddleware` answers 413 ``too_large`` to a body over
  ``[api] max_body_bytes`` (10 MB), or ``max_upload_bytes`` (50 MB) for an
  upload (a multipart body or a route in :data:`UPLOAD_PATHS`), before any
  route reads it (REQ-API-OPS-3). A route in :data:`BODY_CAPS` has a
  smaller cap of its own, named in the refusal.
- :class:`PersonSlots` counts the books work one person runs at a time:
  at most ``[api] imports_at_once_per_person`` (3) statement imports and
  ``exports_at_once_per_person`` (10) exports. One more answers 429
  ``rate_limited`` with ``Retry-After`` (REQ-BOOKS-LIM-2). Routes take a
  slot with :func:`busy_slot`.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.app.errors import AppError
from stonks.journal.store import MAX_IMAGE_BYTES

#: Routes whose body is a file (a CSV statement, a ticker list, an index
#: history): they
#: take ``max_upload_bytes``, like any multipart body.
UPLOAD_PATHS = frozenset(
    {
        "/api/statement-imports",
        "/api/statement-imports/preview",
        "/api/universes",
        "/api/universes/index-history",
    }
)
#: The same for routes with an id: a universe's new ticker list, and what a
#: remote lab worker hands in (the returns of every trial and fitted models).
UPLOAD_PATTERN = re.compile(r"/api/(universes/[^/]+|lab/worker/jobs/[^/]+/complete)")


@dataclass(frozen=True)
class BodyCap:
    """A route that never needs the general body limit."""

    path: re.Pattern[str]
    max_bytes: int
    detail: str


#: A journal screenshot is at most 5 MB, sent as base64 in JSON. A bigger one
#: is refused on its declared length, before it is read (REQ-BOOKS-LIM-4).
BODY_CAPS: tuple[BodyCap, ...] = (
    BodyCap(
        path=re.compile(r"/api/journal/trades/[^/]+/images/?"),
        max_bytes=math.ceil(MAX_IMAGE_BYTES / 3) * 4 + 1024,
        detail=f"a screenshot is at most {MAX_IMAGE_BYTES // (1024 * 1024)} MB",
    ),
)

_WINDOW_SECONDS = 60.0
#: Credentials idle this long are dropped, so the map never grows unbounded.
_IDLE_SECONDS = 300.0


class RateLimited(AppError):
    """429 ``rate_limited``: the credential went over the safety ceiling."""

    title = "Too Many Requests"
    http_status = 429
    code = "rate_limited"

    def __init__(self, retry_after_seconds: float, limit: int) -> None:
        super().__init__(
            f"more than {limit} requests a minute from one credential; slow down and retry",
        )
        self.headers = {"Retry-After": str(max(1, math.ceil(retry_after_seconds)))}


class Busy(AppError):
    """429 ``rate_limited``: the person already runs as many of this kind
    of work as they may at once."""

    title = "Too Many Requests"
    http_status = 429
    code = "rate_limited"

    def __init__(self, kind: str, limit: int, retry_after_seconds: int) -> None:
        noun = _KIND_NOUNS.get(kind, kind)
        super().__init__(
            f"You already have {limit} {noun} running. Try again in about"
            f" {retry_after_seconds} seconds."
        )
        self.headers = {"Retry-After": str(max(1, retry_after_seconds))}


#: What a slot kind is called in the 429 message.
_KIND_NOUNS = {"import": "imports", "export": "exports"}


class PersonSlots:
    """Work in flight per ``(kind, person)``, in memory.

    One process holds the API, so a dict is enough. :meth:`take` returns
    the function that gives the slot back; a request gives it back when it
    ends, whatever its answer."""

    def __init__(self) -> None:
        self._busy: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def take(
        self, kind: str, person: str, limit: int, *, retry_after: int = 10
    ) -> Callable[[], None]:
        """Hold one slot, or raise :class:`Busy` when ``limit`` are held.
        ``limit`` 0 turns the limit off (the slot is still counted)."""
        key = (kind, person)
        with self._lock:
            held = self._busy.get(key, 0)
            if limit > 0 and held >= limit:
                raise Busy(kind, limit, retry_after)
            self._busy[key] = held + 1
        given_back = False

        def release() -> None:
            nonlocal given_back
            with self._lock:
                if given_back:
                    return
                given_back = True
                left = self._busy.get(key, 0) - 1
                if left > 0:
                    self._busy[key] = left
                else:
                    self._busy.pop(key, None)

        return release

    def in_use(self, kind: str, person: str) -> int:
        with self._lock:
            return self._busy.get((kind, person), 0)


class RateCeiling:
    """A sliding one-minute window per credential key, in memory.

    One process holds the API (``stonks serve``), so a dict is enough; a
    restart resets the counts, which only ever lets a script through."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._last_sweep = clock()

    def hit(self, key: str, limit: int) -> None:
        """Count one request for ``key``; raise :class:`RateLimited` over
        ``limit`` a minute. ``limit`` 0 turns the ceiling off."""
        if limit <= 0:
            return
        now = self._clock()
        with self._lock:
            self._sweep(now)
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= _WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= limit:
                raise RateLimited(_WINDOW_SECONDS - (now - hits[0]), limit)
            hits.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def _sweep(self, now: float) -> None:
        if now - self._last_sweep < _IDLE_SECONDS:
            return
        self._last_sweep = now
        idle = [k for k, h in self._hits.items() if not h or now - h[-1] >= _IDLE_SECONDS]
        for key in idle:
            del self._hits[key]


def _over(limit: int) -> str:
    return f"the request body is over {limit // (1024 * 1024)} MB"


def _too_large(detail: str) -> bytes:
    return json.dumps(
        {
            "type": "about:blank",
            "title": "Content Too Large",
            "status": 413,
            "detail": detail,
            "code": "too_large",
        }
    ).encode()


class BodyLimitMiddleware:
    """413 ``too_large`` for a body over the cap. Checks ``Content-Length``
    first, then counts a streamed (chunked) body as it arrives. Pure ASGI so
    streamed responses pass untouched."""

    def __init__(self, app: ASGIApp, *, limits: Callable[[], tuple[int, int]]) -> None:
        self.app = app
        #: ``(max_body_bytes, max_upload_bytes)``, read per request so a
        #: settings change applies without a restart.
        self._limits = limits

    def _limit(self, scope: Scope) -> tuple[int, str]:
        body, upload = self._limits()
        content_type = b""
        for name, value in scope.get("headers", []):
            if name == b"content-type":
                content_type = value.lower()
                break
        path = scope.get("path", "")
        if (
            content_type.startswith(b"multipart/")
            or path in UPLOAD_PATHS
            or UPLOAD_PATTERN.fullmatch(path)
        ):
            return upload, _over(upload)
        for cap in BODY_CAPS:
            if cap.max_bytes < body and cap.path.fullmatch(path):
                return cap.max_bytes, cap.detail
        return body, _over(body)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        limit, detail = self._limit(scope)
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > limit:
                    await _send_413(send, detail)
                    return
        received = 0
        started = False

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge(detail)
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            if not started:
                await _send_413(send, detail)


class _BodyTooLarge(StarletteHTTPException):
    """Raised while a route reads a streamed body past the cap. An HTTP
    exception, so the API's handlers answer the usual 413 problem."""

    def __init__(self, detail: str) -> None:
        super().__init__(413, detail)


async def _send_413(send: Send, detail: str) -> None:
    body = _too_large(detail)
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/problem+json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
