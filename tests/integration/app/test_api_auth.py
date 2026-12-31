"""Auth over HTTP: login with a mandatory second factor, cookies and CSRF,
personal API tokens and scopes, admin routes, the legacy token shim, and
tenant isolation across every user-scoped route."""

from __future__ import annotations

import base64
import json
import re
from datetime import UTC, datetime
from typing import Any

import pyotp
import pytest
from fastapi.testclient import TestClient

from stonks.accounts import DEFAULT_OWNER_ID, Role
from stonks.accounts.users import UserRepository
from stonks.api import create_app
from stonks.app.connections import ConnectionsAppService
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.auth import AuthService
from stonks.connections.providers import fake
from stonks.connections.ratelimit import reset_limiters
from stonks.connections.settings import ConnectionsConfig
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.fakes.signup import FakeMailer
from tests.integration.app.isolation import (
    ACCOUNT_KINDS,
    body_schema,
    changes,
    fill,
    rows_naming,
    self_registered_id,
    signup_service,
)
from tests.integration.app.stepup import allow_step_up
from tests.integration.app.test_api import AUTH, LOOPBACK, REMOTE
from tests.integration.auth.helpers import PASSWORD, add_user, make_service, session_principal
from tests.integration.auth.virtual_authenticator import VirtualAuthenticator

BASE = "https://testserver"


@pytest.fixture(autouse=True)
def _clean_fakes():
    fake.FAKE_BOOKS.clear()
    reset_limiters()
    yield
    fake.FAKE_BOOKS.clear()
    reset_limiters()


@pytest.fixture
def box() -> SecretBox:
    return SecretBox(KeyRing.parse(f"k1:{generate_key()}"))


@pytest.fixture
def auth(settings, seeded, box) -> AuthService:
    return make_service(
        settings.state.path, legacy="test-token-123", box=box, clock=lambda: datetime.now(UTC)
    )


@pytest.fixture
def app(settings, seeded, fake_source, box, auth):
    settings.api.allowed_hosts = ["testserver"]
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    svc = Services.create(ctx)
    svc.connections = ConnectionsAppService(
        ctx, config=ConnectionsConfig(enabled_providers=("fake",)), box=box
    )
    application = create_app(settings, services=svc)
    application.state.auth = auth
    return application


def _client(app, peer=REMOTE) -> TestClient:
    return TestClient(app, client=peer, base_url=BASE)


@pytest.fixture
def remote(app):
    with _client(app) as c:
        yield c


def _sign_in(client: TestClient, email: str, password: str = PASSWORD) -> dict:
    """Full browser sign-in with TOTP enrolment; returns csrf, secret, codes."""
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["next_step"] == "enrol"
    csrf = {"X-CSRF-Token": body["csrf_token"]}
    start = client.post("/api/auth/mfa/enrol", headers=csrf)
    assert start.status_code == 200, start.text
    secret = start.json()["secret"]
    done = client.post(
        "/api/auth/mfa/enrol/confirm", json={"code": pyotp.TOTP(secret).now()}, headers=csrf
    )
    assert done.status_code == 200, done.text
    return {
        "csrf": {"X-CSRF-Token": done.json()["csrf_token"]},
        "secret": secret,
        "codes": done.json()["recovery_codes"],
    }


# ---- browser flow --------------------------------------------------------------


def test_login_sets_secure_httponly_cookies_and_needs_second_factor(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    resp = remote.post("/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD})
    assert resp.status_code == 200
    cookies = resp.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("__Host-stonks_session="))
    assert "HttpOnly" in session_cookie and "Secure" in session_cookie
    assert "samesite=lax" in session_cookie.lower()
    csrf_cookie = next(c for c in cookies if c.startswith("__Host-stonks_csrf="))
    assert "HttpOnly" not in csrf_cookie
    # Password alone opens nothing.
    me = remote.get("/api/auth/me")
    assert me.status_code == 401 and "mfa_required" in me.json()["detail"]
    assert remote.get("/api/connections").status_code == 401


def test_full_sign_in_then_me_then_logout(remote, settings):
    uid = add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    assert len(s["codes"]) == 10
    me = remote.get("/api/auth/me").json()
    assert me["user_id"] == uid and me["via"] == "session" and me["mfa_enrolled"]
    assert me["scopes"] == ["read", "trade", "lab", "paper"] and me["mfa_fresh"]
    # The console warns 2 minutes before the idle sign-out (REQ-UX-A11Y-9).
    assert me["idle_sign_out_seconds"] == int(settings.auth.session_idle_hours * 3600)
    # Unsafe methods need the CSRF header with the cookie.
    body = {"name": "script", "scopes": ["read"]}
    assert remote.post("/api/auth/tokens", json=body).status_code == 403
    assert remote.post("/api/auth/tokens", json=body, headers=s["csrf"]).status_code == 201
    assert remote.post("/api/auth/logout", headers=s["csrf"]).status_code == 204
    assert remote.get("/api/auth/me").status_code == 401


def test_signing_out_clears_the_reads_the_browser_kept(remote, settings):
    """REQ-API-MOB-3 lets the browser keep reads to ask again with their
    ETag, so a sign-out on a shared device must drop them."""
    add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    assert "private" in remote.get("/api/portfolios").headers["Cache-Control"]
    out = remote.post("/api/auth/logout", headers=s["csrf"])
    assert out.status_code == 204
    assert out.headers["Clear-Site-Data"] == '"cache"'


def test_second_login_verifies_with_code_or_recovery_code(app, settings):
    add_user(settings.state.path, "alice@example.com")
    with _client(app) as first:
        s = _sign_in(first, "alice@example.com")
    with _client(app) as c:
        body = c.post(
            "/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD}
        ).json()
        assert body["next_step"] == "verify"
        csrf = {"X-CSRF-Token": body["csrf_token"]}
        bad = c.post("/api/auth/mfa/verify", json={"code": "000000"}, headers=csrf)
        assert bad.status_code == 401
        ok = c.post("/api/auth/mfa/verify", json={"recovery_code": s["codes"][0]}, headers=csrf)
        assert ok.status_code == 200 and ok.json()["recovery_codes_left"] == 9
        assert c.get("/api/auth/me").status_code == 200


def test_login_is_rate_limited(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    for _ in range(5):
        r = remote.post("/api/auth/login", json={"email": "alice@example.com", "password": "x"})
        assert r.status_code == 401
    r = remote.post("/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


def test_login_errors_never_echo_the_password(remote):
    r = remote.post("/api/auth/login", json={"email": "a@b.c", "password": 12345678901234})
    assert r.status_code == 422 and "12345678901234" not in r.text


PROXY = ("172.31.250.5", 40000)


def _login_ips(settings) -> list[str]:
    with SqliteState(settings.state.path) as state:
        return [r["ip"] for r in state.sql("SELECT ip FROM login_attempts ORDER BY id")]


def test_forwarded_client_ip_is_used_only_behind_a_trusted_proxy(app, settings):
    """``stonks serve`` runs uvicorn with ``forwarded_allow_ips`` =
    ``[api].trusted_proxies``: behind Caddy the real client IP is limited
    and audited, and a spoofed X-Forwarded-For from anyone else is ignored."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    served = ProxyHeadersMiddleware(app, trusted_hosts=["172.31.250.0/24"])
    body = {"email": "nobody@example.com", "password": "wrong password"}
    with TestClient(served, client=PROXY, base_url=BASE) as via_proxy:
        for client_ip in ("198.51.100.1", "198.51.100.2"):
            resp = via_proxy.post(
                "/api/auth/login", json=body, headers={"X-Forwarded-For": client_ip}
            )
            assert resp.status_code == 401
    with TestClient(served, client=REMOTE, base_url=BASE) as direct:
        resp = direct.post("/api/auth/login", json=body, headers={"X-Forwarded-For": "1.2.3.4"})
        assert resp.status_code == 401
    assert _login_ips(settings) == ["198.51.100.1", "198.51.100.2", REMOTE[0]]


def test_one_client_behind_the_proxy_cannot_lock_out_others(app, settings):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    add_user(settings.state.path, "alice@example.com")
    served = ProxyHeadersMiddleware(app, trusted_hosts=["172.31.250.0/24"])
    attacker = {"X-Forwarded-For": "203.0.113.66"}
    with TestClient(served, client=PROXY, base_url=BASE) as c:
        for i in range(5):
            c.post(
                "/api/auth/login",
                json={"email": f"victim{i}@example.com", "password": "guess guess"},
                headers=attacker,
            )
        blocked = c.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": PASSWORD},
            headers=attacker,
        )
        assert blocked.status_code == 429
        ok = c.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": PASSWORD},
            headers={"X-Forwarded-For": "198.51.100.7"},
        )
        assert ok.status_code == 200, ok.text


# ---- tokens and scopes ------------------------------------------------------------


def test_personal_token_works_as_bearer_and_respects_scopes(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    created = remote.post(
        "/api/auth/tokens", json={"name": "ro", "scopes": ["read"]}, headers=s["csrf"]
    ).json()
    token = created["token"]
    assert token.startswith("stk_")
    listed = remote.get("/api/auth/tokens").json()["items"]
    assert [t["id"] for t in listed] == [created["info"]["id"]]
    assert "token" not in listed[0]

    with TestClient(remote.app, client=REMOTE, base_url=BASE) as script:
        bearer = {"Authorization": f"Bearer {token}"}
        assert script.get("/api/strategies", headers=bearer).status_code == 200
        me = script.get("/api/auth/me", headers=bearer).json()
        assert me["via"] == "token" and me["scopes"] == ["read"]
        assert me["idle_sign_out_seconds"] is None  # a token never idles out
        # Read-only token: every unsafe method is refused by the floor.
        denied = script.post(
            "/api/strategies/bah_shadow/promote", json={"reason": "by hand"}, headers=bearer
        )
        assert denied.status_code == 403
        # Tokens can't create tokens.
        assert (
            script.post(
                "/api/auth/tokens", json={"name": "x", "scopes": ["read"]}, headers=bearer
            ).status_code
            == 403
        )

    revoke = remote.delete(f"/api/auth/tokens/{created['info']['id']}", headers=s["csrf"])
    assert revoke.status_code == 204
    assert (
        remote.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    )


def test_scopes_beyond_role_are_refused(remote, settings):
    add_user(settings.state.path, "viewer@example.com", Role.VIEWER)
    s = _sign_in(remote, "viewer@example.com")
    r = remote.post("/api/auth/tokens", json={"name": "x", "scopes": ["trade"]}, headers=s["csrf"])
    assert r.status_code == 403


# ---- legacy token -------------------------------------------------------------------


def test_legacy_env_token_is_the_bootstrap_admin(remote):
    me = remote.get("/api/auth/me", headers=AUTH)
    assert me.status_code == 200
    body = me.json()
    assert body["user_id"] == DEFAULT_OWNER_ID and body["via"] == "legacy"
    assert body["role"] == "admin"
    assert remote.get("/api/auth/check", headers=AUTH).status_code == 200
    assert remote.get("/api/auth/check").status_code == 401


def test_legacy_token_cannot_do_step_up_actions(remote):
    r = remote.post(
        "/api/auth/users",
        json={
            "email": "x@example.com",
            "display_name": "X",
            "role": "trader",
            "password": PASSWORD,
        },
        headers=AUTH,
    )
    assert r.status_code == 403 and "step_up_required" in r.json()["detail"]


# ---- admin -------------------------------------------------------------------------


def test_admin_user_management_over_http(app, settings, auth):
    auth.bootstrap_admin("owner@example.com", PASSWORD)
    with _client(app) as admin:
        s = _sign_in(admin, "owner@example.com")
        created = admin.post(
            "/api/auth/users",
            json={
                "email": "bob@example.com",
                "display_name": "Bob",
                "role": "trader",
                "password": PASSWORD,
            },
            headers=s["csrf"],
        )
        assert created.status_code == 201, created.text
        bob_id = created.json()["id"]
        users = admin.get("/api/auth/users").json()["items"]
        assert {u["email"] for u in users} >= {"owner@example.com", "bob@example.com"}
        assert all(set(u) == set(users[0]) for u in users)  # identity only
        patched = admin.patch(
            f"/api/auth/users/{bob_id}", json={"role": "viewer"}, headers=s["csrf"]
        )
        assert patched.json()["role"] == "viewer"
        missing = admin.patch(
            "/api/auth/users/usr_nope", json={"role": "viewer"}, headers=s["csrf"]
        )
        assert missing.status_code == 404
    with _client(app) as bob:
        csrf = _sign_in(bob, "bob@example.com")["csrf"]
        # First his own password (REQ-ACCT-AUTH-12), and a viewer manages nobody.
        own = {"current_password": PASSWORD, "new_password": "a phrase only Bob knows"}
        assert bob.post("/api/auth/password", json=own, headers=csrf).status_code == 204
        refused = bob.get("/api/auth/users")
        assert refused.status_code == 403 and refused.json()["code"] == "forbidden"


# ---- tenant isolation ----------------------------------------------------------------


def _user_scoped_routes() -> list[tuple[str, str]]:
    """Every mounted route whose dependencies resolve the caller's principal
    or scope, so a new user-scoped route is covered without editing this test."""
    from fastapi.routing import APIRoute

    from stonks.api import routers
    from stonks.api.deps import current_principal, current_scope

    def walks(dependant) -> bool:
        return any(
            d.call in (current_principal, current_scope) or walks(d) for d in dependant.dependencies
        )

    mounted = [
        *routers.API_ROUTERS,
        *routers.TOKEN_ROUTERS,
        *routers.STREAM_ROUTERS,
        *routers.PUBLIC_ROUTERS,
    ]
    out = []
    for router in mounted:
        for route in router.routes:
            if isinstance(route, APIRoute) and walks(route.dependant):
                out.extend((m, route.path) for m in sorted(route.methods))
    return out


@pytest.fixture(params=ACCOUNT_KINDS)
def pair(request, app, settings, auth) -> tuple[str, str]:
    """Alice and Bob, two traders: made by an admin, or two strangers who
    signed themselves up over HTTP and confirmed their email
    (REQ-ACCT-REG-17)."""
    path = settings.state.path
    if request.param == "admin_created":
        return add_user(path, "alice@example.com"), add_user(path, "bob@example.com")
    mailer = FakeMailer()
    app.state.signup = signup_service(path, auth, mailer)
    ids = []
    c = _client(app)  # the public sign-up routes need no running services
    for name in ("alice", "bob"):
        email = f"{name}@strangers.example.com"
        resp = c.post(
            "/api/auth/signup",
            json={
                "email": email,
                "display_name": name,
                "password": PASSWORD,
                "accept_terms": True,
                "accept_risk": True,
            },
        )
        assert resp.status_code == 202, resp.text
        verify = c.post("/api/auth/signup/verify", json={"token": mailer.last("verify").token()})
        assert verify.json()["status"] == "verified", verify.text
        ids.append(self_registered_id(path, email))
    return ids[0], ids[1]


P256DH = base64.urlsafe_b64encode(b"\x04" + b"\x01" * 64).rstrip(b"=").decode()
AUTH_KEY = base64.urlsafe_b64encode(b"\x02" * 16).rstrip(b"=").decode()


def test_user_a_cannot_reach_user_b_resources_through_any_scoped_route(app, settings, auth, pair):
    path = settings.state.path
    alice_id, bob_id = pair
    _, alice_token = auth.create_token(
        session_principal(alice_id, Role.TRADER), name="a", scopes=["read", "trade", "lab"]
    )
    bob_token_info, bob_token = auth.create_token(
        session_principal(bob_id, Role.TRADER), name="b", scopes=["read", "trade", "lab"]
    )
    alice = {"Authorization": f"Bearer {alice_token}"}
    bob = {"Authorization": f"Bearer {bob_token}"}

    # Step-up routes reach the ownership check (404), not the step-up refusal.
    allow_step_up(app)
    with _client(app) as c:
        # Bob's private things: a connection, a push device, a notification, a token.
        # Connecting needs a step-up (a session), so Bob's link is made in-process.
        # A self-registered person has more steps before that (REQ-ACCT-REG-5),
        # so the row goes straight to the connection store.
        with app.state.services.connections._service() as svc:
            conn = svc.connect_with_keys(
                session_principal(bob_id, Role.TRADER).scope,
                "fake",
                {"token": "bob-secret-xyz"},
                label="Bob",
            )
        bob_conn = conn.id
        with SqliteState(path) as state:
            state.execute(
                "INSERT INTO alerts (level, title, message, created_at, user_id, category)"
                " VALUES ('info', 'bob-only-alert', 'for bob', '2026-09-26T00:00:00+00:00', ?,"
                " 'system')",
                [bob_id],
            )
        bob_unread = c.get("/api/notifications", headers=bob).json()["unread_count"]
        alice_unread = c.get("/api/notifications", headers=alice).json()["unread_count"]
        assert bob_unread >= 1

        bob_markers = [bob_conn, bob_token_info.id, "bob-only-alert", "Bob", bob_id]
        ids = {
            "connection_id": bob_conn,
            "token_id": bob_token_info.id,
            "user_id": bob_id,
            "job": "tick",
        }
        routes = _user_scoped_routes()
        assert ("GET", "/api/connections/{connection_id}") in routes
        assert ("DELETE", "/api/auth/tokens/{token_id}") in routes
        for method, route in routes:
            url = re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1), "x"), route)
            if method == "GET":
                resp = c.get(url, headers=alice)
                assert resp.status_code in (200, 403, 404, 422, 503), (route, resp.status_code)
                for marker in bob_markers:
                    if marker in url:
                        continue  # a 404 may echo the id Alice sent herself
                    assert marker not in resp.text, (route, marker)
            elif "{" in route and "{job}" not in route:
                resp = c.request(method, url, json={}, headers=alice)
                # Another user's id reads as missing, never as forbidden-but-there.
                assert resp.status_code in (403, 404, 422), (method, route, resp.status_code)
                if bob_conn not in url:
                    assert bob_conn not in resp.text

        assert c.get(f"/api/connections/{bob_conn}", headers=alice).status_code == 404
        assert c.delete(f"/api/connections/{bob_conn}", headers=alice).status_code == 404
        assert c.delete(f"/api/auth/tokens/{bob_token_info.id}", headers=alice).status_code == 404
        assert c.get("/api/connections", headers=alice).json()["items"] == []
        assert c.get("/api/notifications", headers=alice).json()["unread_count"] == alice_unread

        # Bob's things are untouched.
        assert c.get(f"/api/connections/{bob_conn}", headers=bob).status_code == 200
        assert c.get("/api/auth/me", headers=bob).status_code == 200
        assert c.get("/api/notifications", headers=bob).json()["unread_count"] == bob_unread


def _every_get_route() -> list[str]:
    """Every mounted GET route, whatever its dependencies (review finding
    AS-08: a route that forgot the principal is exactly the one that leaks)."""
    from fastapi.routing import APIRoute

    from stonks.api import routers

    mounted = [
        *routers.API_ROUTERS,
        *routers.TOKEN_ROUTERS,
        *routers.STREAM_ROUTERS,
        *routers.PUBLIC_ROUTERS,
    ]
    return sorted(
        {
            route.path
            for router in mounted
            for route in router.routes
            if isinstance(route, APIRoute) and "GET" in route.methods
        }
    )


#: High enough that no other row mentions it by chance.
BOB_MESSAGE_ID = 990_017_533


def _seed_bob(app, path, bob_id: str) -> tuple[list[str], dict[str, str]]:
    """Bob's private rows: a notification, a job, a draft, a portfolio with
    an order, a snapshot and a subscription, a watchlist, a screen, an
    assistant chat, a CSV import and a private universe. The markers his
    rows carry, and his ids by the field names routes use."""
    from stonks.accounts import PortfolioRepository
    from stonks.accounts.scope import Scope

    services = app.state.services
    bob_job = services.runner.store.create("backtest", {"marker": "BOBJOBPARAM"}, owner_id=bob_id)
    # Finished, so the app's start-up recovery leaves it as it is.
    services.runner.store.finish(bob_job.id, "succeeded", result={"marker": "BOBJOBRESULT"})
    now = "2026-09-26T00:00:00+00:00"
    with SqliteState(path) as state:
        bob_scope = Scope(user_id=bob_id, role=Role.TRADER)
        bob_pf = PortfolioRepository(state).create(bob_scope, name="BOBBOOK").id
        state.execute(
            "INSERT INTO alerts (level, title, message, created_at, user_id, category)"
            " VALUES ('info', 'BOBALERT', 'for bob', ?, ?, 'system')",
            [now, bob_id],
        )
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id) VALUES ('bob-order-1', 'BOBSECRET.US',"
            " 'buy', 7, 'market', 'filled', '2026-03-20T00:00:00+00:00',"
            " '2026-03-20T00:00:00+00:00', ?)",
            [bob_pf],
        )
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, cash, positions_json, total_value,"
            " portfolio_id) VALUES ('2026-03-20T00:00:00+00:00', 4242.42,"
            " '{\"BOBSECRET.US\": 7}', 9999.99, ?)",
            [bob_pf],
        )
        state.execute(
            "INSERT INTO strategy_drafts (id, name, kind, spec_json, status, created_at,"
            " updated_at, owner_id) VALUES ('draft_bob', 'BOBDRAFT', 'rule', '{}', 'draft',"
            " ?, ?, ?)",
            [now, now, bob_id],
        )
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
            " created_at, updated_at) VALUES ('sub_bob', ?, 'bah_shadow', ?, 'paper', ?, ?)",
            [bob_id, bob_pf, now, now],
        )
        state.execute(
            "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
            " VALUES ('wl_bob', ?, 'BOBLIST', '[\"UP.US\"]', ?, ?)",
            [bob_id, now, now],
        )
        state.execute(
            "INSERT INTO screens (id, owner_id, name, spec_json, created_at, updated_at)"
            " VALUES ('scr_bob', ?, 'BOBSCREEN', '{}', ?, ?)",
            [bob_id, now, now],
        )
        state.execute(
            "INSERT INTO assistant_conversations (id, owner_id, title, active_leaf_id,"
            " created_at, updated_at) VALUES ('cnv_bob', ?, 'BOBCHATTITLE', ?, ?, ?)",
            [bob_id, BOB_MESSAGE_ID, now, now],
        )
        state.execute(
            "INSERT INTO assistant_messages (id, conversation_id, role, content, created_at)"
            " VALUES (?, 'cnv_bob', 'user', 'BOBCHATTEXT', ?)",
            [BOB_MESSAGE_ID, now],
        )
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, label, status, created_at,"
            " updated_at) VALUES ('con_bobcsv', ?, 'csv', 'BOBCSV', 'active', ?, ?)",
            [bob_id, now, now],
        )
        state.execute(
            "INSERT INTO statement_imports (id, user_id, portfolio_id, connection_id, filename,"
            " mapping_json, rows_total, rows_added, rows_duplicate, rows_skipped, created_at)"
            " VALUES ('imp_bob', ?, ?, 'con_bobcsv', 'BOBIMPORT.csv', '{}', 1, 1, 0, 0, ?)",
            [bob_id, bob_pf, now],
        )
    # A private universe (REQ-UNIV-SET-23): his alone until he shares it.
    from stonks.app.universes import UniverseCreate

    services.universes.create(
        UniverseCreate(
            id="u_bob", kind="list", name="BOBUNIVERSE", spec={"tickers": ["BOBUNIV.US"]}
        ),
        session_principal(bob_id, Role.TRADER),
    )
    markers = [
        "BOBUNIVERSE",
        "BOBUNIV.US",
        "BOBALERT",
        "BOBSECRET",
        "BOBBOOK",
        "BOBDRAFT",
        "BOBJOBPARAM",
        "BOBJOBRESULT",
        "BOBLIST",
        "BOBSCREEN",
        "BOBCHATTITLE",
        "BOBCHATTEXT",
        "BOBCSV",
        "BOBIMPORT.csv",
        bob_job.id,
    ]
    ids = {
        "job_id": bob_job.id,
        "draft_id": "draft_bob",
        "portfolio_id": bob_pf,
        "subscription_id": "sub_bob",
        "watchlist_id": "wl_bob",
        "screen_id": "scr_bob",
        "universe_id": "u_bob",
        "conversation_id": "cnv_bob",
        "message_id": str(BOB_MESSAGE_ID),
        "connection_id": "con_bobcsv",
        "import_id": "imp_bob",
        "user_id": bob_id,
        "owner_id": bob_id,
    }
    return markers, ids


def _alice_headers(auth, alice_id: str) -> dict[str, str]:
    _, token = auth.create_token(
        session_principal(alice_id, Role.TRADER), name="a", scopes=["read", "trade", "lab"]
    )
    return {"Authorization": f"Bearer {token}"}


def test_no_get_route_shows_another_users_data(app, settings, auth, pair):
    """Seed Bob's private rows and walk every GET route as Alice, with Bob's
    ids in the path and in ``portfolio_id``. None of Bob's markers may come
    back."""
    # Two requests per route pass the safety ceiling as routes are added. The
    # ceiling has its own tests (test_api_hardening.py).
    settings.api.rate_ceiling_per_minute = 0
    path = settings.state.path
    alice_id, bob_id = pair
    alice = _alice_headers(auth, alice_id)
    markers, ids = _seed_bob(app, path, bob_id)
    bob_pf = ids["portfolio_id"]
    routes = _every_get_route()
    assert "/api/alerts" in routes and "/api/jobs/{job_id}" in routes
    settings.api.rate_ceiling_per_minute = 0  # a 429 would hide the routes after it
    with _client(app) as c:
        for route in routes:
            url = re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1), "x"), route)
            for params in ({}, {"portfolio_id": bob_pf}):
                resp = c.get(url, params=params, headers=alice)
                assert resp.status_code in (200, 403, 404, 409, 422, 503), (
                    route,
                    resp.status_code,
                )
                for marker in markers:
                    if marker in url:
                        continue  # a 404 may echo the id Alice sent herself
                    assert marker not in resp.text, (route, params, marker)


#: Write routes the sweep leaves out, each because it acts on the caller
#: alone and would end Alice's own session partway through the walk.
SELF_ONLY_WRITES = {
    ("POST", "/api/auth/logout"),
    ("DELETE", "/api/account"),
}


def _every_write_route() -> list[tuple[str, Any]]:
    """Every mounted POST, PUT, PATCH and DELETE route, whatever its
    dependencies, with the route itself for its body schema."""
    from fastapi.routing import APIRoute

    from stonks.api import routers

    mounted = [
        *routers.API_ROUTERS,
        *routers.TOKEN_ROUTERS,
        *routers.STREAM_ROUTERS,
        *routers.PUBLIC_ROUTERS,
    ]
    out = []
    for router in mounted:
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            for method in sorted(route.methods - {"GET", "HEAD", "OPTIONS"}):
                if (method, route.path) not in SELF_ONLY_WRITES:
                    out.append((method, route))
    return out


def test_no_write_route_reads_or_changes_another_users_data(app, settings, auth, pair):
    """REQ-QUAL-TEST-8: walk every write route as Alice with Bob's ids in
    the path, the body (built from the route's schema) and ``portfolio_id``.
    No answer may carry Bob's markers, and afterwards every state row that
    names Bob is exactly as it was, with nothing new added to his name."""
    settings.api.rate_ceiling_per_minute = 0  # a 429 would hide the routes after it
    path = settings.state.path
    alice_id, bob_id = pair
    alice = _alice_headers(auth, alice_id)
    markers, ids = _seed_bob(app, path, bob_id)
    keys = [*markers, *ids.values()]
    routes = _every_write_route()
    assert ("DELETE", "/api/connections/{connection_id}") in {(m, r.path) for m, r in routes}
    allow_step_up(app)
    app.state.services.runner.set_start_gate(lambda kind, owner: False)  # nothing runs
    # Two requests per route pass the safety ceiling as routes are added. The
    # ceiling has its own tests (test_api_hardening.py).
    settings.api.rate_ceiling_per_minute = 0
    before = rows_naming(path, keys)
    with _client(app) as c:
        for method, route in routes:
            url = re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1), "x"), route.path)
            schema = body_schema(route)
            body = fill(schema, ids) if schema is not None else None
            resp = c.request(
                method, url, json=body, params={"portfolio_id": ids["portfolio_id"]}, headers=alice
            )
            assert resp.status_code < 500 or resp.status_code == 503, (
                method,
                route.path,
                resp.status_code,
                resp.text[:300],
            )
            sent = url + json.dumps(body)
            for marker in markers:
                if marker in sent:
                    continue  # an error may echo the id Alice sent herself
                assert marker not in resp.text, (method, route.path, marker)
            # Alice is still signed in, so the rest of the walk still counts.
            assert c.get("/api/auth/me", headers=alice).status_code == 200, (method, route.path)
    assert changes(before, rows_naming(path, keys)) == []


def test_open_reads_on_loopback_still_work_without_credentials(app):
    with _client(app, peer=LOOPBACK) as c:
        assert c.get("/api/strategies").status_code == 200
        assert c.get("/api/auth/me").status_code == 401


def test_me_tells_a_signed_out_console_whether_reads_are_open(app):
    """BUG-1: the console learns this from /api/auth/me alone, so it never
    probes a data route (and gets a 401) before anyone signs in."""
    with _client(app, peer=LOOPBACK) as c:
        resp = c.get("/api/auth/me")
        assert resp.status_code == 401 and resp.json()["code"] == "reads_open"
    with _client(app, peer=REMOTE) as c:
        resp = c.get("/api/auth/me")
        assert resp.status_code == 401 and resp.json()["code"] == "not_authenticated"


def test_a_visitor_learns_whether_reads_are_open_without_a_refused_request(app, settings):
    """With no cookie and no token the console asks the public sign-up
    settings, not /api/auth/me, whose 401 would be an error in the browser log."""
    for peer, on, says in ((LOOPBACK, True, True), (REMOTE, True, False), (LOOPBACK, False, False)):
        settings.api.open_reads_on_loopback = on
        with _client(app, peer=peer) as c:
            resp = c.get("/api/auth/signup")
        assert (resp.status_code, resp.json()["reads_open"]) == (200, says), (peer, on)


# ---- passkeys (REQ-ACCT-MFA-9, REQ-UX-PHONE-11) -----------------------------------

ORIGIN = {"Origin": "https://testserver"}


def _add_passkey(client, csrf: dict) -> VirtualAuthenticator:
    phone = VirtualAuthenticator(origin="https://testserver")
    options = client.post("/api/auth/passkeys/options", headers=csrf | ORIGIN)
    assert options.status_code == 200, options.text
    answer = phone.create(options.json()["options"])
    added = client.post(
        "/api/auth/passkeys",
        json={"name": "Phone", "credential": answer},
        headers=csrf | ORIGIN,
    )
    assert added.status_code == 201, added.text
    assert added.json()["name"] == "Phone"
    return phone


def test_add_a_passkey_then_sign_in_with_it(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    first = _sign_in(remote, "alice@example.com")
    phone = _add_passkey(remote, first["csrf"])
    listed = remote.get("/api/auth/passkeys").json()["items"]
    assert [p["name"] for p in listed] == ["Phone"]
    assert "public_key" not in listed[0]

    remote.post("/api/auth/logout", headers=first["csrf"])
    login = remote.post(
        "/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD}
    ).json()
    assert login["next_step"] == "verify" and login["passkey"] is True
    csrf = {"X-CSRF-Token": login["csrf_token"]}
    options = remote.post("/api/auth/passkeys/verify/options", headers=csrf | ORIGIN)
    assert options.status_code == 200, options.text
    answer = phone.get(options.json()["options"])
    done = remote.post(
        "/api/auth/passkeys/verify", json={"credential": answer}, headers=csrf | ORIGIN
    )
    assert done.status_code == 200, done.text
    assert done.json()["method"] == "passkey"
    me = remote.get("/api/auth/me").json()
    assert me["mfa_fresh"] is True


def test_passkeys_need_the_sites_own_origin(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    first = _sign_in(remote, "alice@example.com")
    for headers in ({}, {"Origin": "https://evil.example"}, {"Origin": "http://testserver"}):
        resp = remote.post("/api/auth/passkeys/options", headers=first["csrf"] | headers)
        assert resp.status_code == 422, (headers, resp.text)


def test_a_refused_passkey_is_a_401_and_removal_works(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    first = _sign_in(remote, "alice@example.com")
    phone = _add_passkey(remote, first["csrf"])
    options = remote.post("/api/auth/passkeys/verify/options", headers=first["csrf"] | ORIGIN)
    answer = phone.get(options.json()["options"], origin="https://evil.example")
    resp = remote.post(
        "/api/auth/passkeys/verify", json={"credential": answer}, headers=first["csrf"] | ORIGIN
    )
    assert resp.status_code == 401, resp.text
    [key] = remote.get("/api/auth/passkeys").json()["items"]
    gone = remote.delete(f"/api/auth/passkeys/{key['id']}", headers=first["csrf"])
    assert gone.status_code == 204, gone.text
    assert remote.get("/api/auth/passkeys").json()["items"] == []
    assert remote.delete("/api/auth/passkeys/nope", headers=first["csrf"]).status_code == 404


# ---- console language on the account (REQ-QUAL-I18N-9) ---------------------------


def test_me_has_no_language_until_the_person_picks_one(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    _sign_in(remote, "alice@example.com")
    assert remote.get("/api/auth/me").json()["language"] is None


def test_the_choice_is_kept_on_the_account_and_audited(remote, settings):
    uid = add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    resp = remote.put("/api/auth/me/language", json={"language": "el"}, headers=s["csrf"])
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"language": "el"}
    assert remote.get("/api/auth/me").json()["language"] == "el"
    with SqliteState(settings.state.path) as state:
        assert UserRepository(state).get(uid).language == "el"
        audit = state.sql(
            "SELECT details_json FROM audit_log WHERE action = 'user.language' AND target_id = ?",
            [uid],
        )
    assert len(audit) == 1 and '"el"' in audit[0]["details_json"]
    # Back to following the browser.
    cleared = remote.put("/api/auth/me/language", json={"language": None}, headers=s["csrf"])
    assert cleared.json() == {"language": None}
    assert remote.get("/api/auth/me").json()["language"] is None


def test_the_choice_follows_the_person_to_another_browser(app, settings):
    add_user(settings.state.path, "alice@example.com")
    with _client(app) as first:
        s = _sign_in(first, "alice@example.com")
        first.put("/api/auth/me/language", json={"language": "el"}, headers=s["csrf"])
    with _client(app) as second:
        resp = second.post(
            "/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD}
        )
        csrf = {"X-CSRF-Token": resp.json()["csrf_token"]}
        done = second.post(
            "/api/auth/mfa/verify", json={"recovery_code": s["codes"][0]}, headers=csrf
        )
        assert done.status_code == 200, done.text
        assert second.get("/api/auth/me").json()["language"] == "el"


def test_an_unknown_language_is_refused(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    resp = remote.put("/api/auth/me/language", json={"language": "fr"}, headers=s["csrf"])
    assert resp.status_code == 422
    assert remote.get("/api/auth/me").json()["language"] is None


def test_the_language_needs_the_csrf_header(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    _sign_in(remote, "alice@example.com")
    assert remote.put("/api/auth/me/language", json={"language": "el"}).status_code == 403


def test_signed_out_cannot_set_a_language(remote):
    assert remote.put("/api/auth/me/language", json={"language": "el"}).status_code in (401, 403)


# ---- region format on the account (REQ-QUAL-I18N-4) ----------------------------


def test_me_has_no_region_format_until_the_person_picks_one(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    _sign_in(remote, "alice@example.com")
    assert remote.get("/api/auth/me").json()["number_locale"] is None


def test_the_region_format_is_kept_on_the_account_and_audited(remote, settings):
    uid = add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    resp = remote.put("/api/auth/me/format", json={"number_locale": "de-DE"}, headers=s["csrf"])
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"number_locale": "de-DE"}
    assert remote.get("/api/auth/me").json()["number_locale"] == "de-DE"
    with SqliteState(settings.state.path) as state:
        assert UserRepository(state).get(uid).number_locale == "de-DE"
        audit = state.sql(
            "SELECT details_json FROM audit_log WHERE action = 'user.number_locale'"
            " AND target_id = ?",
            [uid],
        )
    assert len(audit) == 1 and '"de-DE"' in audit[0]["details_json"]
    cleared = remote.put("/api/auth/me/format", json={"number_locale": None}, headers=s["csrf"])
    assert cleared.json() == {"number_locale": None}
    assert remote.get("/api/auth/me").json()["number_locale"] is None


@pytest.mark.parametrize("bad", ["", "x", "de_DE", "de-DE; DROP", "de-DE\n", "a" * 40, "12-34"])
def test_a_region_format_that_is_no_locale_tag_is_refused(remote, settings, bad):
    add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    resp = remote.put("/api/auth/me/format", json={"number_locale": bad}, headers=s["csrf"])
    assert resp.status_code == 422
    assert remote.get("/api/auth/me").json()["number_locale"] is None


def test_the_region_format_needs_the_csrf_header(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    _sign_in(remote, "alice@example.com")
    resp = remote.put("/api/auth/me/format", json={"number_locale": "de-DE"})
    assert resp.status_code == 403


# ---- time zone on the account (REQ-ACCT-ID-9) ------------------------------------------


def _zone(remote, s, **body):
    return remote.put("/api/auth/me/timezone", json=body, headers=s["csrf"])


def test_the_time_zone_is_kept_and_quiet_hours_and_summaries_use_it(remote, settings):
    from stonks.notify.prefs import PreferenceStore

    uid = add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    assert remote.get("/api/auth/me").json()["timezone"] is None
    resp = _zone(remote, s, timezone="Europe/Athens")
    assert resp.status_code == 200 and resp.json() == {"timezone": "Europe/Athens"}
    assert remote.get("/api/auth/me").json()["timezone"] == "Europe/Athens"
    with SqliteState(settings.state.path) as state:
        assert PreferenceStore(state).settings(uid).timezone == "Europe/Athens"
        rows = state.sql("SELECT details_json FROM audit_log WHERE action = 'user.timezone'")
    # The row outlives the account, so it never says where the person is.
    assert [r["details_json"] for r in rows] == ["{}"]
    digest = remote.get("/api/notifications/digest").json()
    assert digest["timezone"] == "Europe/Athens"


def test_the_browsers_zone_never_replaces_a_choice(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    first = _zone(remote, s, timezone="Europe/Berlin", only_if_unset=True)
    assert first.json() == {"timezone": "Europe/Berlin"}
    travelling = _zone(remote, s, timezone="Asia/Tokyo", only_if_unset=True)
    assert travelling.json() == {"timezone": "Europe/Berlin"}
    # UTC is a choice like any other
    assert _zone(remote, s, timezone="UTC").json() == {"timezone": "UTC"}
    assert remote.get("/api/auth/me").json()["timezone"] == "UTC"


def test_an_unknown_time_zone_is_refused(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    resp = _zone(remote, s, timezone="Mars/Olympus")
    assert resp.status_code == 422 and "timezone_unknown" in resp.text
    assert remote.get("/api/auth/me").json()["timezone"] is None


def test_the_time_zone_needs_the_csrf_header(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    _sign_in(remote, "alice@example.com")
    assert remote.put("/api/auth/me/timezone", json={"timezone": "UTC"}).status_code == 403


# ---- token expiry and console idempotency keys --------------------------------------


def test_new_tokens_expire_after_365_days_and_never_is_refused(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    made = remote.post(
        "/api/auth/tokens", json={"name": "mcp", "scopes": ["read"]}, headers=s["csrf"]
    )
    assert made.status_code == 201, made.text
    ends = datetime.fromisoformat(made.json()["info"]["expires_at"])
    assert 364 <= (ends - datetime.now(UTC)).days <= 365
    for days in (None, 366, 0):
        body = {"name": "x", "scopes": ["read"], "expires_in_days": days}
        assert remote.post("/api/auth/tokens", json=body, headers=s["csrf"]).status_code == 422


def test_the_console_must_send_an_idempotency_key_on_every_post(remote, settings):
    add_user(settings.state.path, "alice@example.com")
    s = _sign_in(remote, "alice@example.com")
    body = {"name": "Family book"}
    missing = remote.post("/api/portfolios", json=body, headers=s["csrf"])
    assert missing.status_code == 400
    assert missing.json()["code"] == "idempotency_key_required"
    keyed = {**s["csrf"], "Idempotency-Key": "console-1"}
    first = remote.post("/api/portfolios", json=body, headers=keyed)
    assert first.status_code == 201, first.text
    again = remote.post("/api/portfolios", json=body, headers=keyed)
    assert again.json() == first.json() and again.headers["Idempotent-Replayed"] == "true"
    names = [p["name"] for p in remote.get("/api/portfolios").json()["items"]]
    assert names.count("Family book") == 1
    # Sign-in and the other /api/auth/ routes need no key.
    assert remote.post("/api/auth/logout", headers=s["csrf"]).status_code == 204


def test_two_people_may_use_the_same_key(app, settings):
    add_user(settings.state.path, "alice@example.com")
    add_user(settings.state.path, "bob@example.com")
    with _client(app) as a, _client(app) as b:
        sa = _sign_in(a, "alice@example.com")
        sb = _sign_in(b, "bob@example.com")
        key = {"Idempotency-Key": "same"}
        ra = a.post("/api/portfolios", json={"name": "A"}, headers={**sa["csrf"], **key})
        rb = b.post("/api/portfolios", json={"name": "B"}, headers={**sb["csrf"], **key})
        assert ra.status_code == rb.status_code == 201
        assert ra.json()["id"] != rb.json()["id"]
