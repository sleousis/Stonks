"""The deputy can only stop trading (REQ-OPS-ABS-1, REQ-OPS-ABS-2).

The walk below calls every route of the app as a signed-in deputy with a
fresh second factor. Whatever is not on the short list answers 403, so a
route added later is closed to the deputy until someone decides otherwise."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

import pyotp
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from stonks.accounts import DEFAULT_OWNER_ID, NotFound, Role, Scope, UserRepository
from stonks.api import create_app
from stonks.api.deps import DEPUTY_ROUTES
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.halts import HaltService, KillSwitchRequest, ResumeRequest
from stonks.app.services import Services
from stonks.auth import Permission, PermissionDenied
from stonks.auth.policy import POLICY, role_may
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from stonks.telegram.commands import principal_for
from tests.integration.app.test_api import REMOTE
from tests.integration.auth.helpers import PASSWORD, add_user, make_service, session_principal

BASE = "https://testserver"
EMAIL = "deputy@example.com"

#: Routes nobody is signed in on yet, or that answer before any sign-in.
#: They know no role, so a deputy reaches them like anyone else.
OPEN_PERMISSIONS = {Permission.PUBLIC, Permission.SIGN_IN}

#: Reads anyone on the network gets without signing in. They resolve no
#: person, so there is no role to refuse. The last two need a secret link.
PUBLIC_READS = {
    ("GET", "/api/auth/contact"),
    ("GET", "/api/schedule/market"),
    ("GET", "/api/calendar-feed/{token}.ics"),
    ("GET", "/api/notifications/unsubscribe"),
}

#: What a deputy may hold: read, stop, and their own account.
DEPUTY_PERMISSIONS = {
    Permission.PUBLIC,
    Permission.SIGN_IN,
    Permission.READ,
    Permission.TRADING_STOP,
    Permission.TRADING_STOP_ALL,
    Permission.RECOVERY_CODES,
    Permission.PASSWORD_CHANGE,
    Permission.ACCOUNT_SELF,
    Permission.ACCESS_END,
    Permission.ACCOUNT_EXPORT,
    Permission.ACCOUNT_DELETE,
}


@pytest.fixture
def auth(settings, seeded):
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    return make_service(settings.state.path, box=box, clock=lambda: datetime.now(UTC))


@pytest.fixture
def app(settings, seeded, fake_source, auth):
    settings.api.allowed_hosts = ["testserver"]
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    return application


@pytest.fixture
def deputy(app, settings):
    """A browser signed in as the deputy, second factor included."""
    add_user(settings.state.path, EMAIL, role=Role.DEPUTY)
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        # The console sends a fresh key with every POST.
        c.event_hooks["request"].append(
            lambda r: r.headers.__setitem__("Idempotency-Key", uuid.uuid4().hex)
        )
        login = c.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert login.status_code == 200, login.text
        c.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        secret = c.post("/api/auth/mfa/enrol").json()["secret"]
        done = c.post("/api/auth/mfa/enrol/confirm", json={"code": pyotp.TOTP(secret).now()})
        assert done.status_code == 200, done.text
        c.headers["X-CSRF-Token"] = done.json()["csrf_token"]
        yield c


def _routes(routes) -> list[APIRoute]:
    out: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            out.append(route)
        elif hasattr(route, "original_router"):
            out.extend(_routes(route.original_router.routes))
    return out


def _calls(app) -> set[tuple[str, str]]:
    return {
        (method, r.path)
        for r in _routes(app.routes)
        if r.path.startswith("/api/")
        for method in r.methods - {"HEAD", "OPTIONS"}
    }


def _open(app) -> set[tuple[str, str]]:
    """Routes the app answers without any credential."""
    from tests.integration.app.test_api_permissions import _permissions

    return {
        (method, r.path)
        for r in _routes(app.routes)
        for method in r.methods
        if OPEN_PERMISSIONS & set(_permissions(r.dependant))
    }


def test_the_list_names_real_routes_only(app):
    assert DEPUTY_ROUTES - _calls(app) == set()


def test_every_other_route_refuses_the_deputy(app, deputy):
    """Not read status, stop or their own sign-in: refused, reads included."""
    calls = _calls(app) - DEPUTY_ROUTES - _open(app) - PUBLIC_READS
    assert len(calls) > 300
    got = {}
    for method, path in sorted(calls):
        answer = deputy.request(method, re.sub(r"\{[^}]+\}", "1", path), json={})
        if answer.status_code != 403:
            got[(method, path)] = answer.status_code
    assert got == {}


def test_the_deputy_reads_the_status_and_their_account(deputy):
    for path in ("/api/health", "/api/health/report", "/api/status/outages", "/api/halts"):
        assert deputy.get(path).status_code == 200, path
    me = deputy.get("/api/auth/me").json()
    assert me["role"] == "deputy"
    assert sorted(me["scopes"]) == ["read", "stop"]
    assert deputy.post("/api/auth/logout").status_code == 204
    assert deputy.get("/api/auth/me").status_code == 401


def test_the_deputy_stops_everything_and_cannot_lift_it(deputy, settings):
    body = {"scope": "global", "reason": "the owner is away"}
    stopped = deputy.post("/api/halts/kill", json=body)
    assert stopped.status_code == 201, stopped.text
    halt = stopped.json()
    assert halt["active"] and halt["scope"] == "global" and halt["halt"] == "all"
    again = deputy.post("/api/halts/kill", json=body)
    assert again.status_code == 201 and again.json()["id"] == halt["id"]
    resume = {"reason": "back", "confirmation": "RESUME TRADING"}
    assert deputy.post(f"/api/halts/{halt['id']}/resume", json=resume).status_code == 403
    assert deputy.post(f"/api/halts/{halt['id']}/clear", json=resume).status_code == 403
    assert deputy.get(f"/api/halts/{halt['id']}").json()["active"] is True
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT actor FROM audit_log WHERE action = 'kill_switch.engage'")
        user = UserRepository(state).get_by_email(EMAIL)
    assert row["actor"] == f"user:{user.id}"


def test_stopping_cancels_the_orders_working_at_the_broker(settings, seeded, monkeypatch):
    """The deputy's stop runs the same cancel as an admin's, on every book."""
    user_id = add_user(settings.state.path, EMAIL, role=Role.DEPUTY)
    halts = HaltService(AppContext(settings))
    asked = []
    monkeypatch.setattr(
        halts,
        "_cancel_working",
        lambda state, scope, halt, ip, pressed: asked.append((scope, halt.scope)),
    )
    who = session_principal(user_id, Role.DEPUTY, mfa_fresh=False)
    halts.engage_kill(who, KillSwitchRequest(scope="global", reason="away"))
    assert [(s.user_id, scope) for s, scope in asked] == [(user_id, "global")]


def test_the_service_refuses_a_deputy_without_the_http_floor(settings, seeded):
    user_id = add_user(settings.state.path, EMAIL, role=Role.DEPUTY)
    halts = HaltService(AppContext(settings))
    who = session_principal(user_id, Role.DEPUTY)
    with pytest.raises(ValidationError, match="global"):
        halts.engage_kill(who, KillSwitchRequest(scope="user", reason="r"))
    view = halts.engage_kill(
        Scope(user_id=user_id, role=Role.DEPUTY), KillSwitchRequest(scope="global", reason="r")
    )
    for caller in (who, Scope(user_id=user_id, role=Role.DEPUTY)):
        with pytest.raises(PermissionDenied):
            halts.resume_kill(caller, view.id, ResumeRequest(reason="r"))


def test_the_policy_gives_a_deputy_nothing_else():
    held = {p for p in POLICY if role_may(Role.DEPUTY, p)}
    assert held == DEPUTY_PERMISSIONS
    assert not Role.DEPUTY.can_trade and not Role.DEPUTY.is_admin


def test_naming_a_deputy_is_stored_as_the_smallest_role(settings, seeded, auth):
    """A query that reads ``users.role`` alone sees a viewer, never more."""
    path = settings.state.path
    user_id = add_user(path, "trader@example.com", role=Role.TRADER)
    owner = session_principal(DEFAULT_OWNER_ID, Role.ADMIN)
    assert auth.update_user(owner, user_id, role=Role.DEPUTY).user.role is Role.DEPUTY
    with SqliteState(path) as state:
        [row] = state.sql("SELECT role, is_deputy FROM users WHERE id = ?", [user_id])
        assert (row["role"], row["is_deputy"]) == ("viewer", 1)
        assert UserRepository(state).get(user_id).role is Role.DEPUTY
        assert principal_for(state, user_id) is None  # no Telegram commands
    assert auth.update_user(owner, user_id, role=Role.TRADER).user.role is Role.TRADER
    with SqliteState(path) as state:
        [row] = state.sql("SELECT role, is_deputy FROM users WHERE id = ?", [user_id])
        assert (row["role"], row["is_deputy"]) == ("trader", 0)
        with pytest.raises(NotFound):
            UserRepository(state).get("usr_none")


def test_a_token_from_before_reads_the_status_and_stops_nothing(app, settings, auth):
    path = settings.state.path
    user_id = add_user(path, "trader@example.com", role=Role.TRADER)
    trader = session_principal(user_id, Role.TRADER)
    _, token = auth.create_token(trader, name="old", scopes=["read", "trade"])
    auth.update_user(session_principal(DEFAULT_OWNER_ID, Role.ADMIN), user_id, role=Role.DEPUTY)
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, client=REMOTE, base_url=BASE, headers=headers) as c:
        assert c.get("/api/portfolios").status_code == 403
        body = {"scope": "global", "reason": "r"}
        assert c.post("/api/halts/kill", json=body).status_code == 403


# ---- the yearly practice (REQ-OPS-ABS-6) --------------------------------------------------

PRACTICE = "/api/deputy-practice"


@pytest.fixture
def admin(app, settings, auth):
    """An admin's token and one paper portfolio of their own."""
    from stonks.accounts import PortfolioRepository
    from tests.integration.app.multiuser.conftest import accept_documents, bearer

    uid = add_user(settings.state.path, "ada@example.com", role=Role.ADMIN)
    accept_documents(settings, uid)
    scope = Scope(user_id=uid, role=Role.ADMIN)
    with SqliteState(settings.state.path) as state:
        book = PortfolioRepository(state).create(scope, name="Practice book")
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        c.headers.update(bearer(auth, uid, Role.ADMIN, ["read", "trade", "lab", "admin"]))
        c.book = book.id
        yield c


def test_the_deputy_practises_on_one_paper_portfolio(admin, deputy, settings):
    assert deputy.get(PRACTICE).json()["status"] is None
    assert deputy.post(f"{PRACTICE}/start").status_code == 409
    made = admin.post(f"{PRACTICE}/arrange", json={"portfolio_id": admin.book})
    assert made.status_code == 201, made.text
    assert admin.post(f"{PRACTICE}/arrange", json={"portfolio_id": admin.book}).status_code == 409

    # nothing stops before the deputy has started the clock
    assert deputy.post(f"{PRACTICE}/stop").status_code == 409
    begun = deputy.post(f"{PRACTICE}/start").json()
    assert begun["status"] == "started" and "Practice book" not in str(begun)
    stopped = deputy.post(f"{PRACTICE}/stop").json()
    assert stopped["status"] == "stopped" and stopped["seconds"] >= 0
    with SqliteState(settings.state.path) as state:
        [halt] = state.sql("SELECT * FROM risk_halts WHERE kind = 'kill'")
    assert (halt["scope"], halt["portfolio_id"], halt["halt"]) == ("portfolio", admin.book, "all")
    assert halt["cleared_at"] is None  # its owner starts it again

    done = deputy.post(f"{PRACTICE}/finish", json={"unclear": " Which button first? "})
    assert done.json()["status"] == "done"
    [row] = admin.get(f"{PRACTICE}/history").json()["items"]
    assert row["portfolio_name"] == "Practice book" and row["unclear"] == "Which button first?"
    assert row["seconds"] == stopped["seconds"] and row["finished_at"]
    assert deputy.get(PRACTICE).json()["status"] is None


def test_a_real_money_portfolio_is_never_practised_on(admin, deputy, settings, monkeypatch):
    from stonks.app import deputy_practice, halts

    live = lambda state, settings, portfolio_id: portfolio_id == admin.book  # noqa: E731
    with monkeypatch.context() as m:
        m.setattr(deputy_practice, "portfolio_trades_real_money", live)
        refused = admin.post(f"{PRACTICE}/arrange", json={"portfolio_id": admin.book})
        assert refused.status_code == 422 and "real money" in refused.text
    admin.post(f"{PRACTICE}/arrange", json={"portfolio_id": admin.book})
    deputy.post(f"{PRACTICE}/start")
    # it went live after it was arranged: neither service stops it
    for module in (deputy_practice, halts):
        with monkeypatch.context() as m:
            m.setattr(module, "portfolio_trades_real_money", live)
            assert deputy.post(f"{PRACTICE}/stop").status_code == 422
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT 1 FROM risk_halts WHERE kind = 'kill'") == []


def test_an_admin_calls_a_practice_off_and_nobody_else_takes_part(admin, deputy, settings):
    admin.post(f"{PRACTICE}/arrange", json={"portfolio_id": admin.book})
    assert deputy.get(f"{PRACTICE}/history").status_code == 403
    assert admin.get(PRACTICE).status_code == 403
    assert admin.post(f"{PRACTICE}/start").status_code == 403
    assert admin.post(f"{PRACTICE}/call-off").json()["items"][0]["status"] == "called_off"
    assert deputy.post(f"{PRACTICE}/start").status_code == 409
    assert admin.post(f"{PRACTICE}/arrange", json={"portfolio_id": "nope"}).status_code == 404
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET status = 'archived' WHERE id = ?", [admin.book])
    assert admin.post(f"{PRACTICE}/arrange", json={"portfolio_id": admin.book}).status_code == 409
