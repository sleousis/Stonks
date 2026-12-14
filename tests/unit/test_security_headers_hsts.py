"""The app sends Strict-Transport-Security on every https response, so a
server that serves TLS itself (or sits behind a proxy that says https) is
covered without Caddy (REQ-ACCT-SESS-11)."""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient

from stonks.api.csp import HSTS_VALUE, SecurityHeadersMiddleware


def _client(base_url: str, route_hsts: str | None = None) -> TestClient:
    def page(request):
        resp: Response = PlainTextResponse("ok")
        if route_hsts is not None:
            resp.headers["strict-transport-security"] = route_hsts
        return resp

    app = Starlette(routes=[Route("/", page)])
    return TestClient(SecurityHeadersMiddleware(app), base_url=base_url)


def test_https_responses_carry_hsts():
    resp = _client("https://testserver").get("/")
    assert resp.headers["strict-transport-security"] == HSTS_VALUE
    assert "max-age=31536000" in HSTS_VALUE
    assert "includeSubDomains" in HSTS_VALUE


def test_plain_http_does_not():
    """Browsers ignore HSTS over http, and a loopback dev server must not
    pin a name to https."""
    resp = _client("http://testserver").get("/")
    assert "strict-transport-security" not in resp.headers


def test_a_route_header_is_kept():
    resp = _client("https://testserver", route_hsts="max-age=60").get("/")
    assert resp.headers["strict-transport-security"] == "max-age=60"
