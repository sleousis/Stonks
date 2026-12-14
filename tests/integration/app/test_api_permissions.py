"""Every unsafe route declares the permission it needs, and the policy is
enforced over HTTP: traders and lab tokens can't reach admin routes, and
the audit actor comes from the caller, never from the request body."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from stonks.accounts import DEFAULT_OWNER_ID, Role
from stonks.api import create_app
from stonks.api.deps import permission_of
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.auth import AuthService
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.integration.app.test_api import REMOTE
from tests.integration.auth.helpers import add_user, make_service, session_principal

BASE = "https://testserver"
_SAFE = {"GET", "HEAD", "OPTIONS"}

#: Sign-in routes check their own credentials (password, pending session).
PUBLIC_UNSAFE = {
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/mfa/enrol"),
    ("POST", "/api/auth/mfa/enrol/confirm"),
    ("POST", "/api/auth/mfa/verify"),
    # Passkeys answer the same second-factor step as /mfa/verify: they need
    # the pending (or signed-in) session cookie, not a permission.
    ("POST", "/api/auth/passkeys/verify/options"),
    ("POST", "/api/auth/passkeys/verify"),
    # Open sign-up: no principal exists yet (docs/design/open-signup.md 8.5).
    ("POST", "/api/auth/signup"),
    ("POST", "/api/auth/signup/verify"),
    ("POST", "/api/auth/signup/resend"),
    ("POST", "/api/auth/password/forgot"),
    ("POST", "/api/auth/password/reset"),
    # The code screen: a session past the password only, like /mfa/verify.
    ("POST", "/api/auth/mfa/recovery"),
    # Links that prove a mailbox: no session (REQ-ACCT-REG-15, REQ-NOTIF-MAIL-8).
    ("POST", "/api/auth/mfa/recovery/confirm"),
    ("POST", "/api/auth/password/reset/lost-factor"),
    ("POST", "/api/auth/alert-email/confirm"),
}


def _api_routes(routes) -> list[APIRoute]:
    """Every APIRoute of the app, through included routers (FastAPI keeps
    them nested as ``_IncludedRouter`` objects)."""
    out: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            out.append(route)
        elif hasattr(route, "original_router"):
            out.extend(_api_routes(route.original_router.routes))
    return out


def _permissions(dependant) -> list:
    found = []
    for dep in dependant.dependencies:
        perm = permission_of(dep.call)
        if perm is not None:
            found.append(perm)
        found.extend(_permissions(dep))
    return found


@pytest.fixture
def auth(settings, seeded) -> AuthService:
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    return make_service(
        settings.state.path, legacy="test-token-123", box=box, clock=lambda: datetime.now(UTC)
    )


@pytest.fixture
def app(settings, seeded, fake_source, auth):
    settings.api.allowed_hosts = ["testserver"]
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    return application


def test_every_unsafe_route_declares_a_permission(app):
    missing = []
    seen = 0
    for route in _api_routes(app.routes):
        for method in sorted(route.methods - _SAFE):
            seen += 1
            if (method, route.path) in PUBLIC_UNSAFE:
                continue
            if not _permissions(route.dependant):
                missing.append((method, route.path))
    assert seen > 30
    assert missing == []


def test_openapi_lists_the_permission_per_route(app):
    paths = app.openapi()["paths"]
    # STRAT3: promoting needs the go-live permission, which asks a fresh
    # second factor.
    assert paths["/api/strategies/{strategy_id}/promote"]["post"]["x-permission"] == (
        "strategy.go_live"
    )
    assert paths["/api/ticks"]["post"]["x-permission"] == "operations.run"
    # AS-15: a backup is an operation.
    assert paths["/api/backups"]["post"]["x-permission"] == "operations.run"
    assert "x-permission" not in paths["/api/auth/login"]["post"]


def test_public_allowlist_is_not_stale(app):
    unsafe = {(m, r.path) for r in _api_routes(app.routes) for m in r.methods - _SAFE}
    assert unsafe >= PUBLIC_UNSAFE


def _token(auth, user_id: str, role: Role, scopes: list[str]) -> dict:
    _, token = auth.create_token(session_principal(user_id, role), name="t", scopes=scopes)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("POST", "/api/strategies/bah_active/retire", {"reason": "because"}),
        ("POST", "/api/strategies/bah_active/shadow", {"reason": "because"}),
        ("POST", "/api/ticks", {"dry_run": True}),
        ("POST", "/api/ingest/runs", {"tickers": ["NEW.US"]}),
        ("POST", "/api/schedule/tick/run-now", {}),
        ("DELETE", "/api/universes/any", None),
    ],
)
def test_traders_cannot_call_admin_routes(app, settings, auth, method, url, body):
    uid = add_user(settings.state.path, "trader@example.com", Role.TRADER)
    headers = _token(auth, uid, Role.TRADER, ["read", "trade", "lab"])
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        resp = c.request(method, url, json=body, headers=headers)
    assert resp.status_code == 403, resp.text


def test_trader_puts_own_draft_on_trial_but_not_another_traders(app, settings, auth):
    """NB-02: On trial is paper only, so the draft's owner may register it.
    Another trader's draft stays out of reach. Approval needs a fresh second
    factor, which a token never has. The owner may stop it again."""
    from tests.integration.app.test_studio import TREND

    owner = _token(
        auth,
        add_user(settings.state.path, "owner@example.com", Role.TRADER),
        Role.TRADER,
        ["read", "trade", "lab"],
    )
    other = _token(
        auth,
        add_user(settings.state.path, "other@example.com", Role.TRADER),
        Role.TRADER,
        ["read", "trade", "lab"],
    )
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        created = c.post(
            "/api/studio/drafts", json={"name": "My trend", "spec": TREND}, headers=owner
        )
        assert created.status_code == 201, created.text
        draft_id = created.json()["id"]
        refused = c.post(f"/api/studio/drafts/{draft_id}/register", headers=other)
        assert refused.status_code == 404, refused.text
        resp = c.post(f"/api/studio/drafts/{draft_id}/register", headers=owner)
        assert resp.status_code == 200, resp.text
        assert resp.json()["strategy_status"] == "shadow"
        approve = c.post(
            f"/api/studio/drafts/{draft_id}/enable", json={"reason": "by hand"}, headers=owner
        )
        assert approve.status_code == 403, approve.text
        assert approve.json()["code"] == "step_up_required"
        stop = {"reason": "not good enough"}
        url = f"/api/studio/drafts/{draft_id}/disable"
        assert c.post(url, json=stop, headers=other).status_code == 404
        sid = resp.json()["registered_strategy_id"]
        refused = c.post(f"/api/strategies/{sid}/retire", json=stop, headers=other)
        assert refused.status_code == 403, refused.text
        mine = c.get(f"/api/strategies/{sid}", headers=owner).json()
        assert mine["can_manage"] is True and mine["author"] == "owner"
        assert c.get(f"/api/strategies/{sid}", headers=other).json()["can_manage"] is False
        retired = c.post(f"/api/strategies/{sid}/retire", json=stop, headers=owner)
        assert retired.status_code == 200, retired.text


def test_any_trader_may_write_a_code_draft_once_code_strategies_are_on(app, settings, auth):
    """REQ-STRAT-CODE-2: code runs in the sandbox, so a trader may add a code
    draft (still 403 while the server keeps code strategies off), and
    another trader's code draft stays out of reach. A viewer may not."""
    from tests.integration.app.test_studio import GOOD_CODE

    owner = _token(
        auth,
        add_user(settings.state.path, "coder@example.com", Role.TRADER),
        Role.TRADER,
        ["read", "trade", "lab"],
    )
    other = _token(
        auth,
        add_user(settings.state.path, "other-coder@example.com", Role.TRADER),
        Role.TRADER,
        ["read", "trade", "lab"],
    )
    body = {"name": "My code", "kind": "code", "source_code": GOOD_CODE, "spec": {}}
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        assert c.post("/api/studio/drafts", json=body, headers=owner).status_code == 403
        settings.api.allow_code_strategies = True
        created = c.post("/api/studio/drafts", json=body, headers=owner)
        assert created.status_code == 201, created.text
        draft_id = created.json()["id"]
        assert created.json()["source_code"] == GOOD_CODE
        assert c.get(f"/api/studio/drafts/{draft_id}", headers=other).status_code == 404


def test_viewer_may_not_write_a_code_draft(settings):
    from stonks.auth.policy import Permission, allowed

    assert not allowed(session_principal("v", Role.VIEWER), Permission.CODE_STRATEGIES)
    assert allowed(session_principal("t", Role.TRADER), Permission.CODE_STRATEGIES)


def test_lab_only_token_cannot_trade_or_run_ticks(app, settings, auth):
    uid = add_user(settings.state.path, "lab@example.com", Role.TRADER)
    headers = _token(auth, uid, Role.TRADER, ["lab"])
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        assert c.post("/api/ticks", json={"dry_run": True}, headers=headers).status_code == 403
        kill = c.post("/api/halts/kill", json={"scope": "user", "reason": "stop"}, headers=headers)
        assert kill.status_code == 403


def test_admin_token_may_promote_and_actor_is_the_caller(app, settings, auth):
    headers = _token(auth, DEFAULT_OWNER_ID, Role.ADMIN, ["read", "admin"])
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        resp = c.post(
            "/api/strategies/bah_active/shadow",
            json={"reason": "demote for test", "actor": "someone-else"},
            headers=headers,
        )
    assert resp.status_code == 200, resp.text
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor FROM status_changes WHERE strategy_id = 'bah_active'"
            " ORDER BY id DESC LIMIT 1"
        )
    assert rows[0]["actor"] == f"user:{DEFAULT_OWNER_ID}"
