"""Every unsafe route declares the permission it needs, and the policy is
enforced over HTTP: traders and lab tokens can't reach admin routes, and
the audit actor comes from the caller, never from the request body."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from stonks.accounts import DEFAULT_OWNER_ID, Role
from stonks.api import create_app
from stonks.api.deps import permission_of
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.auth import AuthService, Permission
from stonks.auth.policy import POLICY
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up
from tests.integration.app.test_api import REMOTE
from tests.integration.auth.helpers import add_user, make_service, session_principal

BASE = "https://testserver"
_SAFE = {"GET", "HEAD", "OPTIONS"}

#: The only writes anyone may make without signing in (REQ-API-AUTH-21):
#: open sign-up and the email steps (docs/design/open-signup.md 8.5). Each
#: declares ``public``. A new one needs a line here and a reason.
PUBLIC_WRITES = {
    ("POST", "/api/auth/signup"),
    ("POST", "/api/auth/signup/verify"),
    ("POST", "/api/auth/signup/resend"),
    ("POST", "/api/auth/password/forgot"),
    ("POST", "/api/auth/password/reset"),
    # Links that prove a mailbox: no session (REQ-ACCT-REG-15, REQ-NOTIF-MAIL-8).
    ("POST", "/api/auth/mfa/recovery/confirm"),
    ("POST", "/api/auth/password/reset/lost-factor"),
    ("POST", "/api/auth/alert-email/confirm"),
    # An invite link chooses a first password and opens no session (REQ-UX-HELP-8).
    ("POST", "/api/auth/invite/accept"),
    # One-click email unsubscribe (RFC 8058): the mail client has no session.
    # The sealed token in the link is the credential, and it can only turn
    # email off (REQ-NOTIF-MAIL-3, test_unsubscribe.py).
    ("POST", "/api/notifications/unsubscribe"),
}

#: The steps of signing in declare ``auth.sign_in``: each proves its own
#: credential (the password, or the session that waits for a second factor).
SIGN_IN_WRITES = {
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/mfa/enrol"),
    ("POST", "/api/auth/mfa/enrol/confirm"),
    ("POST", "/api/auth/mfa/verify"),
    # The code screen too: a session past the password only.
    ("POST", "/api/auth/mfa/recovery"),
    ("POST", "/api/auth/passkeys/verify/options"),
    ("POST", "/api/auth/passkeys/verify"),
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


def _filled(path: str) -> str:
    return re.sub(r"\{\w+\}", "x", path)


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


def _writes(app) -> dict[tuple[str, str], list[Permission]]:
    return {
        (method, route.path): _permissions(route.dependant)
        for route in _api_routes(app.routes)
        for method in sorted(route.methods - _SAFE)
    }


def test_every_unsafe_route_declares_a_permission(app):
    """No allowlist: an open write declares ``public`` or ``auth.sign_in``."""
    writes = _writes(app)
    assert len(writes) > 30
    assert [key for key, perms in writes.items() if not perms] == []


def test_only_signup_and_password_reset_writes_are_public(app):
    """REQ-API-AUTH-21: any other unauthenticated write fails here."""
    writes = _writes(app)
    assert {k for k, perms in writes.items() if Permission.PUBLIC in perms} == PUBLIC_WRITES
    assert {k for k, perms in writes.items() if Permission.SIGN_IN in perms} == SIGN_IN_WRITES


def test_every_other_write_is_refused_without_a_credential(app):
    """The declaration is true: signed out, every write but the public ones
    and signing in itself answers 401, whatever it is sent."""
    open_writes = PUBLIC_WRITES | {("POST", "/api/auth/login"), ("POST", "/api/auth/logout")}
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        got = {
            (method, path): c.request(method, _filled(path), json={}).status_code
            for method, path in _writes(app)
            if (method, path) not in open_writes
        }
    assert {key: code for key, code in got.items() if code != 401} == {}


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
    assert paths["/api/auth/login"]["post"]["x-permission"] == "auth.sign_in"
    assert paths["/api/auth/signup"]["post"]["x-permission"] == "public"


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


# ---- a viewer, over every route (REQ-API-AUTH-5) ---------------------------------

#: The writes a viewer's role holds: their own paper books and follows, push
#: devices, tokens, password and account. Nothing else, ever.
VIEWER_WRITES = {
    Permission.READ,  # checked by path below
    Permission.PAPER_MANAGE,
    Permission.NOTIFICATIONS_SELF,
    Permission.TOKENS_MANAGE,
    Permission.TOKENS_REVOKE,
    Permission.RECOVERY_CODES,
    Permission.PASSWORD_CHANGE,
    Permission.ACCOUNT_SELF,
    Permission.ACCESS_END,
    Permission.ACCOUNT_EXPORT,
    Permission.ACCOUNT_DELETE,
}

#: Unsafe methods that only need ``data.read``: their own chats, feed,
#: checklist, demo and read notes, calculations that store nothing for anyone else,
#: and a report of a shared strategy to the admins (REQ-STRAT-SEC-10).
VIEWER_READ_POSTS = (
    "/api/assistant/",
    "/api/calendars/feed",
    "/api/calendars/push",
    "/api/demo",
    "/api/factors/check",
    "/api/factors/rankings/{ranking_id}/explain",
    "/api/factors/rankings/{ranking_id}/scores",
    "/api/factors/sources",
    "/api/factors/values",
    "/api/insights/together",
    "/api/jobs/{job_id}/stream-token",
    "/api/notifications/",
    "/api/onboarding",
    "/api/options/payoff",
    "/api/planner/plan",
    "/api/plans/preview",
    "/api/push/subscriptions/status",
    "/api/screener/jobs",
    "/api/screener/ranges",
    "/api/screener/run",
    "/api/screener/size",
    "/api/strategies/{strategy_id}/report",
    "/api/whats-new/seen",
)


def _viewer_may(perms: list[Permission]) -> bool:
    return all(Role.VIEWER in POLICY[p].roles for p in perms)


def test_a_viewers_writes_touch_only_their_own_things(app):
    """A permission or a ``data.read`` write that opens to viewers shows up
    here, so it is a decision and never an accident."""
    writes = {
        k: p
        for k, p in _writes(app).items()
        if k not in PUBLIC_WRITES | SIGN_IN_WRITES and _viewer_may(p)
    }
    assert {p for perms in writes.values() for p in perms} == VIEWER_WRITES
    unexpected = [
        key
        for key, perms in writes.items()
        if perms == [Permission.READ] and not key[1].startswith(VIEWER_READ_POSTS)
    ]
    assert unexpected == []


@pytest.mark.parametrize("scopes", [["read"], ["read", "paper"]])
def test_a_viewer_gets_403_on_every_write_the_role_lacks(app, settings, auth, scopes):
    """REQ-API-AUTH-5, over the whole route table: as a signed-in browser
    with a fresh second factor, so the role alone is what refuses."""
    uid = add_user(settings.state.path, "viewer@example.com", Role.VIEWER)
    headers = _token(auth, uid, Role.VIEWER, scopes)
    allow_step_up(app)
    refused = {
        k for k, perms in _writes(app).items() if k not in SIGN_IN_WRITES and not _viewer_may(perms)
    }
    assert len(refused) > 100
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        wrong = {}
        for method, path in sorted(refused):
            resp = c.request(method, _filled(path), json={}, headers=headers)
            if resp.status_code != 403 or resp.json()["code"] != "forbidden":
                wrong[(method, path)] = (resp.status_code, resp.text[:200])
    assert wrong == {}


#: Streams that stay open until the client leaves.
ENDLESS = {"/api/console/events"}


def test_a_viewer_reads_every_route_the_role_allows_and_no_other(app, settings, auth):
    uid = add_user(settings.state.path, "viewer@example.com", Role.VIEWER)
    headers = _token(auth, uid, Role.VIEWER, ["read"])
    allow_step_up(app)
    wrong = {}
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        for route in _api_routes(app.routes):
            if "GET" not in route.methods or route.path in ENDLESS | {"/metrics"}:
                continue
            resp = c.get(_filled(route.path), headers=headers)
            may = _viewer_may(_permissions(route.dependant))
            if (resp.status_code in (401, 403)) == may:
                wrong[route.path] = (resp.status_code, resp.text[:200])
    assert wrong == {}
