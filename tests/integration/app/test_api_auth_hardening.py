"""Cookie names (REQ-ACCT-SESS-10), the token use log (REQ-API-AUTH-20),
the code lock (REQ-ACCT-MFA-10) and audited admin reads (REQ-ACCT-TEN-7)
over HTTP."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import Role
from stonks.store.state import SqliteState
from tests.integration.app.test_api import REMOTE
from tests.integration.app.test_api_auth import (  # noqa: F401  (fixtures)
    BASE,
    _client,
    _sign_in,
    app,
    auth,
    box,
    remote,
)
from tests.integration.auth.helpers import PASSWORD, add_user, session_principal

ALICE = "alice@example.com"
LOGIN = {"email": ALICE, "password": PASSWORD}


def _rows(settings, query: str, params=()):
    with SqliteState(settings.state.path) as state:
        return [dict(r) for r in state.sql(query, list(params))]


# ---- REQ-ACCT-SESS-10 ----------------------------------------------------------


def _set_cookies(resp) -> dict[str, str]:
    live = [c for c in resp.headers.get_list("set-cookie") if "max-age=0" not in c.lower()]
    return {c.split("=", 1)[0]: c for c in live}


def test_secure_cookies_carry_the_host_prefix(remote, settings):  # noqa: F811
    add_user(settings.state.path, ALICE)
    cookies = _set_cookies(remote.post("/api/auth/login", json=LOGIN))
    assert set(cookies) == {"__Host-stonks_session", "__Host-stonks_csrf"}
    for cookie in cookies.values():
        # What a browser demands before it keeps a __Host- cookie.
        assert "Secure" in cookie and "Path=/" in cookie and "domain" not in cookie.lower()


def test_a_planted_plain_cookie_opens_nothing_while_the_prefix_is_on(remote, settings):  # noqa: F811
    add_user(settings.state.path, ALICE)
    _sign_in(remote, ALICE)
    value = remote.cookies.get("__Host-stonks_session")
    remote.cookies.clear()
    remote.cookies.set("stonks_session", value)
    assert remote.get("/api/auth/me").status_code == 401


def test_without_secure_the_plain_names_sign_in_and_keep_csrf(app, auth, settings):  # noqa: F811
    auth.settings = auth.settings.model_copy(update={"cookie_secure": False})
    add_user(settings.state.path, ALICE)
    with TestClient(app, client=REMOTE, base_url="http://testserver") as c:
        assert set(_set_cookies(c.post("/api/auth/login", json=LOGIN))) == {
            "stonks_session",
            "stonks_csrf",
        }
        c.cookies.clear()
        s = _sign_in(c, ALICE)
        body = {"name": "x", "scopes": ["read"]}
        assert c.post("/api/auth/tokens", json=body).status_code in (400, 403)
        headers = s["csrf"] | {"Idempotency-Key": "k1"}
        assert c.post("/api/auth/tokens", json=body, headers=headers).status_code == 201


def test_the_console_key_rule_still_sees_the_prefixed_cookie(remote, settings):  # noqa: F811
    add_user(settings.state.path, ALICE)
    s = _sign_in(remote, ALICE)
    r = remote.post("/api/watchlists", json={"name": "x"}, headers=s["csrf"])
    assert r.status_code == 400 and r.json()["code"] == "idempotency_key_required"


def test_signing_out_clears_the_cookies(remote, settings):  # noqa: F811
    add_user(settings.state.path, ALICE)
    s = _sign_in(remote, ALICE)
    assert remote.post("/api/auth/logout", headers=s["csrf"]).status_code == 204
    assert not [c for c in remote.cookies.jar if c.value]


# ---- REQ-API-AUTH-20 and REQ-ACCT-TOK-9 ----------------------------------------


def test_a_person_sees_the_last_uses_of_their_token(app, settings):  # noqa: F811
    add_user(settings.state.path, ALICE)
    add_user(settings.state.path, "bob@example.com")
    with _client(app) as alice, _client(app) as bob, _client(app) as script:
        csrf = _sign_in(alice, ALICE)["csrf"]
        made = alice.post(
            "/api/auth/tokens", json={"name": "s", "scopes": ["read"]}, headers=csrf
        ).json()
        token_id = made["info"]["id"]
        assert made["info"]["stale"] is False
        bearer = {"Authorization": f"Bearer {made['token']}"}
        assert script.get("/api/watchlists", headers=bearer).status_code == 200
        assert script.get("/api/auth/me", headers=bearer).status_code == 200

        page = alice.get(f"/api/auth/tokens/{token_id}/uses").json()
        assert [u["route_group"] for u in page["items"]] == ["auth", "watchlists"]
        assert {u["ip"] for u in page["items"]} == {REMOTE[0]}

        # The list is for the signed-in person, never for the token itself.
        own = script.get(f"/api/auth/tokens/{token_id}/uses", headers=bearer)
        assert own.status_code == 403
        _sign_in(bob, "bob@example.com")
        assert bob.get(f"/api/auth/tokens/{token_id}/uses").status_code == 404


# ---- REQ-ACCT-MFA-10 -----------------------------------------------------------


def test_a_locked_account_is_told_to_ask_an_admin(remote, settings):  # noqa: F811
    uid = add_user(settings.state.path, ALICE)
    s = _sign_in(remote, ALICE)
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET mfa_failures = 99 WHERE id = ?", [uid])
    r = remote.post("/api/auth/mfa/verify", json={"code": "000000"}, headers=s["csrf"])
    assert r.status_code == 403 and r.json()["code"] == "mfa_locked"


# ---- REQ-ACCT-TEN-7 ------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "action"),
    [
        ("/api/auth/users", "admin.read.users"),
        ("/api/auth/users?origin=self", "admin.read.signups"),
        ("/api/portfolio/totals", "admin.read.totals"),
        ("/api/insights/totals", "admin.read.insights_totals"),
        ("/api/auth/users/{uid}/real-money", "admin.read.real_money"),
        ("/api/auth/users/{uid}/quotas", "admin.read.quotas"),
    ],
)
def test_every_admin_read_across_users_leaves_one_audit_row(app, auth, settings, path, action):  # noqa: F811
    uid = add_user(settings.state.path, ALICE)
    admin_id = add_user(settings.state.path, "root@example.com", Role.ADMIN)
    _, token = auth.create_token(
        session_principal(admin_id, Role.ADMIN), name="a", scopes=["read", "admin"]
    )
    with _client(app) as c:
        r = c.get(path.format(uid=uid), headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200, r.text
    rows = _rows(settings, "SELECT * FROM audit_log WHERE action LIKE 'admin.read.%'")
    assert [(x["action"], x["actor"], x["ip"]) for x in rows] == [
        (action, f"user:{admin_id}", REMOTE[0])
    ]
    assert rows[0]["target_id"] == (uid if "{uid}" in path else None)
