"""The ``Idempotency-Key`` header on POST requests (REQ-API-WRITE-2).

Pure ASGI middleware over :class:`stonks.app.idempotency.IdempotencyStore`:

- a POST with a key runs once per user and key; a repeat with the same
  body within ``[api] idempotency_hours`` gets the first answer back with
  ``Idempotent-Replayed: true``;
- the same key with another body: 422 ``idempotency_key_reused``;
- a repeat while the first still runs: 409 ``idempotency_key_in_flight``;
- a console request (the session cookie, no bearer token) without a key:
  400 ``idempotency_key_required``, except sign-in and the other
  ``/api/auth/`` routes. Scripts with a token may leave the key out.

The caller is resolved before the key is looked up, so a revoked
credential never gets a kept answer: it falls through to the route, which
refuses it. Event streams are never kept, and neither is an answer with
``Retry-After`` (a refusal that passes, like a running tick): the same key
runs again once the wait is over.

An answer with ``Cache-Control: no-store`` shows a one-time secret
(:data:`stonks.api.deps.SHOWN_ONCE`). It is never written to the store,
only that the request ran: a repeat gets 409 ``conflict`` and does not run.

A client that goes away while its write runs (REQ-API-ERR-11): the route
still runs to the end in its own transaction, so the write lands whole or
not at all, and its answer is kept although it could not be sent. A repeat
with the same key gets that answer instead of writing twice.
"""

from __future__ import annotations

import json
from functools import partial
from typing import Any

import anyio.to_thread
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stonks.api.cookies import session_cookie
from stonks.app.idempotency import MAX_KEY_LENGTH, IdempotencyStore, Stored, fingerprint
from stonks.logging import get_logger

_log = get_logger("stonks.api.idempotency")

IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"

#: Routes a console calls without a key: signing in and out, the second
#: factor, consents. They create no record a double click could repeat.
EXEMPT_PREFIXES = ("/api/auth/",)

_CSRF_HEADER = "x-csrf-token"


def _problem(status: int, code: str, detail: str, path: str) -> bytes:
    titles = {400: "Bad Request", 409: "Conflict", 422: "Unprocessable Content"}
    return json.dumps(
        {
            "type": "about:blank",
            "title": titles.get(status, "Error"),
            "status": status,
            "detail": detail,
            "instance": path,
            "code": code,
        }
    ).encode()


async def _send(
    send: Send,
    status: int,
    body: bytes,
    content_type: str = "application/problem+json",
    extra: list[tuple[bytes, bytes]] | None = None,
) -> None:
    headers = [
        (b"content-type", content_type.encode()),
        (b"content-length", str(len(body)).encode()),
        *(extra or []),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _valid_key(key: str) -> bool:
    return 0 < len(key) <= MAX_KEY_LENGTH and key.isascii() and key.isprintable()


class IdempotencyMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or scope.get("method") != "POST" or not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        key = request.headers.get(IDEMPOTENCY_HEADER)
        bearer = request.headers.get("authorization")
        console = bearer is None and bool(_session_cookie(_auth_of(scope), request))
        if key is None:
            if console and not path.startswith(EXEMPT_PREFIXES):
                body = _problem(
                    400,
                    "idempotency_key_required",
                    "the console sends an Idempotency-Key header with every POST",
                    path,
                )
                await _send(send, 400, body)
                return
            await self.app(scope, receive, send)
            return
        if not _valid_key(key):
            detail = f"Idempotency-Key must be 1-{MAX_KEY_LENGTH} printable ASCII characters"
            await _send(send, 400, _problem(400, "bad_request", detail, path))
            return

        body, more = await _read_body(receive)
        replay = _replaying(body, receive)
        user_id = await anyio.to_thread.run_sync(_user_of, scope, request, bearer)
        store: IdempotencyStore | None = getattr(scope["app"].state, "idempotency", None)
        if user_id is None or store is None or more:
            # Not signed in (the route refuses it) or no store: run as usual.
            await self.app(scope, replay, send)
            return
        query = scope.get("query_string", b"").decode("latin-1")
        fp = fingerprint("POST", f"{path}?{query}", body)
        claim = await anyio.to_thread.run_sync(store.claim, user_id, key, fp)
        if claim == "mismatch":
            detail = "this Idempotency-Key was already used for another request"
            await _send(send, 422, _problem(422, "idempotency_key_reused", detail, path))
            return
        if claim == "running":
            detail = "a request with this Idempotency-Key is still running; retry shortly"
            await _send(
                send,
                409,
                _problem(409, "idempotency_key_in_flight", detail, path),
                extra=[(b"retry-after", b"1")],
            )
            return
        if isinstance(claim, Stored) and claim.shown_once:
            detail = (
                "this request already went through, and its answer is shown only once; "
                "send it with a new key to run it again"
            )
            await _send(send, 409, _problem(409, "conflict", detail, path))
            return
        if isinstance(claim, Stored):
            await _send(
                send,
                claim.status,
                claim.body,
                claim.content_type or "application/json",
                extra=[(REPLAYED_HEADER.lower().encode(), b"true")],
            )
            return
        await self._run_and_keep(scope, replay, send, store, user_id, key)

    async def _run_and_keep(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        store: IdempotencyStore,
        user_id: str,
        key: str,
    ) -> None:
        status = 500
        content_type: str | None = None
        stream = False
        passing = False
        shown_once = False
        gone = False
        chunks: list[bytes] = []

        async def capture(message: Message) -> None:
            nonlocal status, content_type, stream, passing, shown_once, gone
            if message["type"] == "http.response.start":
                status = int(message["status"])
                for name, value in message.get("headers", []):
                    if name.lower() == b"content-type":
                        content_type = value.decode("latin-1")
                    elif name.lower() == b"retry-after":
                        passing = True
                    elif name.lower() == b"cache-control":
                        shown_once = b"no-store" in value.lower()
                stream = bool(content_type and content_type.startswith("text/event-stream"))
            elif message["type"] == "http.response.body" and not (stream or shown_once):
                chunks.append(message.get("body", b""))
            if gone:
                return
            try:
                await send(message)
            except OSError:
                if stream:
                    raise
                # The client went away: the write still finishes and its
                # answer is kept for the repeat.
                gone = True
                _log.info("idempotency.client_gone", status=status)

        try:
            await self.app(scope, receive, capture)
        except BaseException:
            await anyio.to_thread.run_sync(store.release, user_id, key)
            raise
        if stream or passing:
            await anyio.to_thread.run_sync(store.release, user_id, key)
            return
        try:
            keep = partial(store.finish, shown_once=shown_once)
            await anyio.to_thread.run_sync(
                keep, user_id, key, status, content_type, b"".join(chunks)
            )
        except Exception as exc:  # keeping the answer must never fail the request
            _log.warning("idempotency.keep_failed", error=type(exc).__name__)


async def _read_body(receive: Receive) -> tuple[bytes, bool]:
    """The whole request body. ``more`` is True only when the client went
    away part way (the request then runs as usual and fails there)."""
    parts: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return b"".join(parts), True
        parts.append(message.get("body", b""))
        if not message.get("more_body", False):
            return b"".join(parts), False


def _replaying(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


def _auth_of(scope: Scope) -> Any:
    """The app's ``AuthService`` (a test may set ``app.state.auth``)."""
    app: Any = scope["app"]
    auth = getattr(app.state, "auth", None)
    if auth is None:
        auth = getattr(getattr(app.state, "services", None), "auth", None)
    return auth


def _session_cookie(auth: Any, request: Request) -> str | None:
    if auth is None:
        return None
    return session_cookie(request, secure=auth.settings.cookie_secure)


def _user_of(scope: Scope, request: Request, bearer: str | None) -> str | None:
    """The user behind the request's credential, or None when it has none
    that works (the route then answers the usual 401 or 403)."""
    auth = _auth_of(scope)
    if auth is None:
        return None
    try:
        if bearer is not None:
            scheme, _, token = bearer.partition(" ")
            if scheme.lower() != "bearer" or not token:
                return None
            return auth.principal_for_bearer(token.strip()).user_id
        cookie = _session_cookie(auth, request)
        if not cookie:
            return None
        principal = auth.principal_for_session(
            cookie, csrf=request.headers.get(_CSRF_HEADER), unsafe=True
        )
        return principal.user_id
    except Exception:
        return None
