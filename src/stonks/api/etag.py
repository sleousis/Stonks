"""Entity tags: 304 for unchanged reads, 412 for stale writes.

- :class:`ConditionalGetMiddleware` (REQ-API-MOB-3) gives every JSON
  ``GET /api/...`` answer of 200 an ``ETag`` (the route's own, or a hash of
  the body) and ``Cache-Control: private, no-cache``, so a browser keeps it
  and asks again with ``If-None-Match``. When the tag still matches, the
  answer is 304 with no body: a phone on a weak link gets a few bytes
  instead of the whole read. Answers marked ``no-store``, downloads
  (``Content-Disposition``), event streams and errors pass untouched.
  Signing out clears what the browser kept (``Clear-Site-Data``).
- :class:`Preconditions` (REQ-API-WRITE-3) is the dependency for shared
  records (universes, watchlists, playbooks, settings). The read sets the
  record's tag with :meth:`Preconditions.tag`. A write calls
  :meth:`Preconditions.check` first: when the request sends ``If-Match``
  and the record's current tag is not in it, the write is refused with 412
  ``precondition_failed`` and nothing changes. Without ``If-Match`` the
  write goes through as before, so older clients keep working.

A record's tag is a hash of its JSON form with sorted keys, so the read and
the write compare the same thing whatever order the fields come in.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, Request, Response
from fastapi.encoders import jsonable_encoder
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.app.errors import PreconditionFailedError

#: Answers larger than this pass untouched instead of being held to hash.
MAX_TAGGED_BYTES = 8 * 1024 * 1024

_CACHE_CONTROL = "private, no-cache"


def _tag(digest_input: bytes) -> str:
    return '"' + hashlib.sha256(digest_input).hexdigest()[:32] + '"'


def etag_of(value: Any) -> str:
    """The strong tag of a record: a hash of its JSON form, keys sorted."""
    text = json.dumps(
        jsonable_encoder(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return _tag(text.encode("utf-8"))


def _opaque(tag: str) -> str:
    """The tag without its weak marker, for the weak comparison."""
    tag = tag.strip()
    return tag[2:] if tag.startswith("W/") else tag


def tag_matches(header: str | None, tag: str) -> bool:
    """True when ``header`` (an ``If-None-Match`` or ``If-Match`` list) names
    ``tag`` or is ``*``."""
    if not header:
        return False
    wanted = _opaque(tag)
    return any(part.strip() == "*" or _opaque(part) == wanted for part in header.split(","))


class Preconditions:
    """Tags a shared record on read and checks ``If-Match`` on write."""

    def __init__(self, request: Request, response: Response) -> None:
        self._if_match = request.headers.get("if-match")
        self._response = response

    def check(self, current: Callable[[], Any]) -> None:
        """Refuse the write with 412 when ``If-Match`` names another
        version. ``current`` reads the record as the read route returns it,
        and runs only when the request sent ``If-Match``."""
        if not self._if_match:
            return
        if not tag_matches(self._if_match, etag_of(current())):
            raise PreconditionFailedError(
                "This changed since you opened it. Load it again and make your change on the "
                "newer version."
            )

    def tag[T](self, value: T) -> T:
        """Set the record's ``ETag`` on the answer and return the record."""
        self._response.headers["ETag"] = etag_of(value)
        return value


PreconditionsDep = Annotated[Preconditions, Depends(Preconditions)]


class ConditionalGetMiddleware:
    """``ETag`` and 304 on JSON reads under ``/api/`` (REQ-API-MOB-3)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] != "GET"
            or not scope["path"].startswith("/api/")
        ):
            await self.app(scope, receive, send)
            return
        if_none_match = Headers(scope=scope).get("if-none-match")
        start: Message | None = None
        held: list[bytes] = []
        size = 0
        passing = False

        async def flush() -> None:
            # Too big to hold: send what is held and pass the rest through.
            nonlocal passing
            passing = True
            assert start is not None
            await send(start)
            await send({"type": "http.response.body", "body": b"".join(held), "more_body": True})
            held.clear()

        async def wrapped(message: Message) -> None:
            nonlocal start, size, passing
            if passing:
                await send(message)
                return
            if message["type"] == "http.response.start":
                if _taggable(message):
                    start = message
                    return
                passing = True
                await send(message)
                return
            if message["type"] != "http.response.body" or start is None:
                await send(message)
                return
            chunk = message.get("body", b"")
            held.append(chunk)
            size += len(chunk)
            if message.get("more_body", False):
                if size > MAX_TAGGED_BYTES:
                    await flush()
                return
            body = b"".join(held)
            headers = MutableHeaders(scope=start)
            tag = headers.get("etag") or _tag(body)
            headers["ETag"] = tag
            if "cache-control" not in headers:
                headers["Cache-Control"] = _CACHE_CONTROL
            if tag_matches(if_none_match, tag):
                for name in ("content-length", "content-type"):
                    if name in headers:
                        del headers[name]
                await send({**start, "status": 304})
                await send({"type": "http.response.body", "body": b""})
                return
            await send(start)
            await send({"type": "http.response.body", "body": body})

        await self.app(scope, receive, wrapped)


def _taggable(start: Message) -> bool:
    if start["status"] != 200:
        return False
    headers = Headers(raw=start["headers"])
    media = headers.get("content-type", "")
    return (
        media.startswith("application/json")
        and "no-store" not in headers.get("cache-control", "")
        and "content-disposition" not in headers
    )
