"""The browser session's two cookies: their names, setting and clearing.

With ``[auth] cookie_secure`` on (the default) the names carry the
``__Host-`` prefix (REQ-ACCT-SESS-10): a browser then keeps them only when
they came from this exact host, with ``Secure`` and ``Path=/``, so a
sibling subdomain or a plain-http page cannot plant one. Without
``Secure`` a browser refuses the prefix, so the plain names are used.
Only the names of the current mode are ever read."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import Request, Response

from stonks.core.clock import SYSTEM_CLOCK

if TYPE_CHECKING:
    from stonks.auth import NewSession

HOST_PREFIX = "__Host-"


@dataclass(frozen=True)
class CookieNames:
    #: ``HttpOnly``: opens the session.
    session: str
    #: Readable by the console, sent back as ``X-CSRF-Token``.
    csrf: str


_PLAIN = CookieNames(session="stonks_session", csrf="stonks_csrf")
_HOST = CookieNames(session=HOST_PREFIX + _PLAIN.session, csrf=HOST_PREFIX + _PLAIN.csrf)


def cookie_names(secure: bool) -> CookieNames:
    return _HOST if secure else _PLAIN


def session_cookie(request: Request, *, secure: bool) -> str | None:
    """The session cookie's value, under the current mode's name only."""
    return request.cookies.get(cookie_names(secure).session) or None


def set_session_cookies(response: Response, session: NewSession, *, secure: bool) -> None:
    names = cookie_names(secure)
    max_age = max(1, int((session.expires_at - SYSTEM_CLOCK.now()).total_seconds()))
    for name, value, http_only in (
        (names.session, session.token, True),
        (names.csrf, session.csrf_token, False),
    ):
        response.set_cookie(
            name,
            value,
            max_age=max_age,
            path="/",
            secure=secure,
            httponly=http_only,
            samesite="lax",
        )
    # Cookies of the other mode (from before an update or a settings change)
    # are never read by the server, but a stale CSRF one could confuse the console.
    _clear(response, cookie_names(not secure), secure=not secure)


def clear_session_cookies(response: Response, *, secure: bool) -> None:
    for mode in (secure, not secure):
        _clear(response, cookie_names(mode), secure=mode)


def _clear(response: Response, names: CookieNames, *, secure: bool) -> None:
    for name, http_only in ((names.session, True), (names.csrf, False)):
        response.delete_cookie(name, path="/", secure=secure, httponly=http_only, samesite="lax")
