"""The remote MCP over Streamable HTTP with OAuth, tailnet and loopback
only (REQ-API-MCP-22)."""

from __future__ import annotations

import base64
import hashlib
import secrets
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from pydantic import ValidationError
from structlog.testing import capture_logs

from stonks.config import Settings
from stonks.logging import get_logger
from stonks.mcp import call_log
from stonks.mcp.remote.app import build_remote_app
from stonks.mcp.remote.network import is_private_peer, is_tailnet_or_loopback_host
from stonks.mcp.remote.settings import McpRemoteSettings

BASE = "http://127.0.0.1:8765"
API = "http://127.0.0.1:8000"
GOOD = "stk_abc_secret"
LIMITED = "stk_lim_secret"
TAILNET_PEER = ("100.101.102.103", 50000)


@pytest.fixture
def anyio_backend():
    return "asyncio"


# --- where it listens ------------------------------------------------------------


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost"])
def test_loopback_hosts_are_accepted(host):
    assert McpRemoteSettings(host=host).host == host


def test_a_tailnet_host_needs_an_https_public_url():
    with pytest.raises(ValidationError, match="public_url"):
        McpRemoteSettings(host="100.101.102.103")
    ok = McpRemoteSettings(host="100.101.102.103", public_url="https://pc.tail1234.ts.net/")
    assert ok.base_url == "https://pc.tail1234.ts.net"


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "10.0.0.5", "8.8.8.8", "pc"])
def test_lan_wildcard_and_names_are_refused(host):
    with pytest.raises(ValidationError, match="Tailscale"):
        McpRemoteSettings(host=host)


def test_public_url_must_be_https_off_loopback():
    with pytest.raises(ValidationError, match="https"):
        McpRemoteSettings(public_url="http://pc.tail1234.ts.net")
    with pytest.raises(ValidationError):
        McpRemoteSettings(public_url="https://user:pw@pc.tail1234.ts.net")
    assert McpRemoteSettings(public_url="http://127.0.0.1:9000").base_url == "http://127.0.0.1:9000"


def test_settings_live_under_mcp_remote_and_default_to_loopback():
    remote = Settings().mcp.remote
    assert remote.host == "127.0.0.1"
    assert remote.base_url == "http://127.0.0.1:8765"


def test_peer_checks():
    assert is_private_peer("127.0.0.1")
    assert is_private_peer("::ffff:127.0.0.1")
    assert is_private_peer("100.64.0.1")
    assert is_private_peer("100.127.255.254")
    assert is_private_peer("fd7a:115c:a1e0::1")
    assert not is_private_peer("100.128.0.1")
    assert not is_private_peer("192.168.0.2")
    assert not is_private_peer(None)
    assert not is_tailnet_or_loopback_host("pc.tail1234.ts.net")


# --- the app ---------------------------------------------------------------------


def _fake_api(seen: list[str]) -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        auth = request.headers.get("authorization", "")
        seen.append(f"{request.method} {request.url.path} {auth}")
        token = auth.removeprefix("Bearer ")
        if token not in (GOOD, LIMITED):
            return httpx2.Response(401, json={"title": "Unauthorized", "code": "unauthorized"})
        if request.url.path == "/api/auth/me":
            return httpx2.Response(
                200,
                json={
                    "user_id": "u1" if token == GOOD else "u2",
                    "display_name": "Ann",
                    "role": "trader",
                    "via": "token",
                    "scopes": ["read"],
                    "toolsets": None if token == GOOD else ["decisions"],
                },
            )
        if request.url.path == "/api/strategies":
            return httpx2.Response(200, json=[{"id": f"s{i}"} for i in range(120)])
        return httpx2.Response(200, json={"ok": True})

    return httpx2.MockTransport(handler)


@asynccontextmanager
async def _remote(peer=TAILNET_PEER, **settings: Any):
    seen: list[str] = []
    app, provider = build_remote_app(
        McpRemoteSettings(**settings), api_url=API, transport=_fake_api(seen)
    )
    inner = app.app
    async with inner.router.lifespan_context(inner):
        transport = httpx2.ASGITransport(app=app, client=peer)
        async with httpx2.AsyncClient(transport=transport, base_url=BASE) as http:
            yield http, provider, seen, transport


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


async def _sign_in(http: httpx2.AsyncClient, api_token: str = GOOD) -> dict[str, Any]:
    redirect = "http://127.0.0.1:33418/callback"
    reg = await http.post(
        "/register",
        json={
            "redirect_uris": [redirect],
            "client_name": "test",
            "token_endpoint_auth_method": "none",
        },
    )
    assert reg.status_code == 201, reg.text
    client_id = reg.json()["client_id"]
    verifier, challenge = _pkce()
    auth = await http.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st8",
        },
    )
    assert auth.status_code == 302, auth.text
    login = urlsplit(auth.headers["location"])
    assert login.path == "/oauth/login"
    request_id = parse_qs(login.query)["request"][0]
    page = await http.get("/oauth/login", params={"request": request_id})
    assert page.status_code == 200
    assert "Personal API token" in page.text
    assert 'name="viewport"' in page.text
    done = await http.post(
        "/oauth/login", content=f"request={request_id}&token={api_token}".encode()
    )
    assert done.status_code == 302, done.text
    back = urlsplit(done.headers["location"])
    query = parse_qs(back.query)
    assert query["state"] == ["st8"]
    tok = await http.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "redirect_uri": redirect,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    assert tok.status_code == 200, tok.text
    return {"client_id": client_id, **tok.json()}


@pytest.mark.anyio
async def test_peers_off_the_tailnet_get_403():
    for peer in (("8.8.8.8", 1), ("192.168.1.10", 1), ("100.128.0.1", 1)):
        async with _remote(peer=peer) as (http, *_):
            resp = await http.get("/.well-known/oauth-authorization-server")
            assert resp.status_code == 403, peer


@pytest.mark.anyio
async def test_funnel_requests_get_403_and_tailnet_peers_pass():
    async with _remote() as (http, *_):
        ok = await http.get("/.well-known/oauth-authorization-server")
        assert ok.status_code == 200
        assert ok.json()["issuer"].rstrip("/") == BASE
        funnel = await http.get(
            "/.well-known/oauth-authorization-server", headers={"Tailscale-Funnel-Request": "?1"}
        )
        assert funnel.status_code == 403


@pytest.mark.anyio
async def test_mcp_without_a_token_is_401_with_resource_metadata():
    async with _remote() as (http, *_):
        resp = await http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert resp.status_code == 401
        assert "resource_metadata" in resp.headers.get("www-authenticate", "")


@pytest.mark.anyio
async def test_sign_in_refuses_the_shared_token_and_a_bad_one():
    async with _remote() as (http, provider, *_):
        reg = await http.post(
            "/register",
            json={
                "redirect_uris": ["http://127.0.0.1:1/cb"],
                "token_endpoint_auth_method": "none",
            },
        )
        client_id = reg.json()["client_id"]
        _, challenge = _pkce()
        auth = await http.get(
            "/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": "http://127.0.0.1:1/cb",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        request_id = parse_qs(urlsplit(auth.headers["location"]).query)["request"][0]
        shared = await http.post(
            "/oauth/login", content=f"request={request_id}&token=the-shared-token".encode()
        )
        assert shared.status_code == 400
        assert "stk_" in shared.text
        bad = await http.post(
            "/oauth/login", content=f"request={request_id}&token=stk_nope".encode()
        )
        assert bad.status_code == 401
        assert "<script" not in bad.text
        gone = await http.get("/oauth/login", params={"request": "made-up"})
        assert gone.status_code == 400


@pytest.mark.anyio
async def test_signed_in_tools_act_as_the_user_and_results_are_capped(monkeypatch):
    async with _remote() as (http, provider, seen, transport):
        tokens = await _sign_in(http)
        authed = httpx2.AsyncClient(
            transport=transport,
            base_url=BASE,
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        async with authed, Client(streamable_http_client(f"{BASE}/mcp", http_client=authed)) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert {"whoami", "list_strategies"} <= names
            with capture_logs() as logs:
                monkeypatch.setattr(call_log, "_log", get_logger("test"))
                res = await c.call_tool("list_strategies", {})
            assert not res.is_error, res.content
            [line] = [e for e in logs if e["event"] == "mcp.tool_call"]
            assert (line["tool"], line["user_id"], line["outcome"]) == (
                "list_strategies",
                "u1",
                "ok",
            )
            assert len((await c.list_resources()).resources) == 2
            assert len((await c.list_resource_templates()).resource_templates) == 1
            data = res.structured_content
            assert data is not None
            assert len(data["items"]) == 50
            assert "truncated" in data
            prompts = {p.name for p in (await c.list_prompts()).prompts}
            assert "morning_check" in prompts
        # The API saw the user's own personal token, never the OAuth token.
        assert any(f"Bearer {GOOD}" in line for line in seen if "/api/strategies" in line)
        assert not any(tokens["access_token"] in line for line in seen)


@pytest.mark.anyio
async def test_a_limited_token_sees_and_calls_only_its_groups(monkeypatch):
    async with _remote() as (http, _, _, transport):
        tokens = await _sign_in(http, LIMITED)
        authed = httpx2.AsyncClient(
            transport=transport,
            base_url=BASE,
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        async with authed, Client(streamable_http_client(f"{BASE}/mcp", http_client=authed)) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert "whoami" in names
            assert "list_strategies" not in names
            assert "list_trade_decisions" in names
            with capture_logs() as logs:
                monkeypatch.setattr(call_log, "_log", get_logger("test"))
                res = await c.call_tool("list_strategies", {})
            assert res.is_error
            [line] = [e for e in logs if e["event"] == "mcp.tool_call"]
            assert (line["tool"], line["user_id"], line["outcome"]) == (
                "list_strategies",
                "u2",
                "refused",
            )
            assert (await c.list_resources()).resources == []
            assert (await c.list_resource_templates()).resource_templates == []
            with pytest.raises(MCPError, match="tool groups"):
                await c.read_resource("stonks://portfolios")
            assert "tool groups" in res.content[0].text  # type: ignore[union-attr]
            prompts = {p.name for p in (await c.list_prompts()).prompts}
            assert "morning_check" not in prompts


@pytest.mark.anyio
async def test_refresh_rotates_and_revoke_ends_the_sign_in():
    async with _remote() as (http, provider, *_):
        tokens = await _sign_in(http)
        fresh = await http.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
                "client_id": tokens["client_id"],
            },
        )
        assert fresh.status_code == 200, fresh.text
        new = fresh.json()
        assert new["refresh_token"] != tokens["refresh_token"]
        reuse = await http.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
                "client_id": tokens["client_id"],
            },
        )
        assert reuse.status_code == 400
        assert provider.grant_for(new["access_token"]) is not None
        # The SDK's /revoke asks public clients for a secret, so revoke directly.
        access = await provider.load_access_token(new["access_token"])
        assert access is not None
        await provider.revoke_token(access)
        assert provider.grant_for(new["access_token"]) is None
        assert (
            await provider.load_refresh_token(
                await provider.get_client(tokens["client_id"]),  # type: ignore[arg-type]
                new["refresh_token"],
            )
            is None
        )
