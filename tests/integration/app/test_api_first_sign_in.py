"""First sign-in over HTTP: the first password an admin set (REQ-ACCT-AUTH-12),
the invite link (REQ-UX-HELP-8) and ending other access (REQ-ACCT-AUTH-11)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from stonks.store.state import SqliteState
from tests.fakes.signup import FakeMailer
from tests.integration.app.isolation import signup_service
from tests.integration.app.test_api_auth import (  # noqa: F401 - fixtures
    _client,
    _sign_in,
    app,
    auth,
    box,
)
from tests.integration.auth.helpers import PASSWORD, add_user

NEW = "a password only I know 42"


@pytest.fixture
def admin(app, auth):  # noqa: F811
    auth.bootstrap_admin("owner@example.com", PASSWORD)
    with _client(app) as c:
        c.headers.update(_sign_in(c, "owner@example.com")["csrf"])
        yield c


def test_nothing_opens_before_the_first_password_is_changed(app, auth, admin):  # noqa: F811
    made = admin.post(
        "/api/auth/users",
        json={
            "email": "bob@example.com",
            "display_name": "Bob",
            "role": "trader",
            "password": PASSWORD,
        },
    )
    assert made.status_code == 201, made.text
    auth._consent_versions = lambda: {"terms": 1}  # the terms are due too, and wait
    c = _client(app)
    c.headers.update(_sign_in(c, "bob@example.com")["csrf"])
    assert c.get("/api/auth/me").json()["password_change_due"] is True
    for method, path in (
        ("GET", "/api/portfolios"),
        ("GET", "/api/strategies"),
        ("GET", "/api/auth/sessions"),
        ("POST", "/api/auth/tokens"),
        ("POST", "/api/auth/consents"),
    ):
        r = c.request(method, path, json={} if method == "POST" else None)
        assert r.status_code == 403, (path, r.text)
        assert r.json()["code"] == "password_change_required", path

    def change(new):
        return c.post(
            "/api/auth/password", json={"current_password": PASSWORD, "new_password": new}
        )

    same = change(PASSWORD)
    assert same.status_code == 422 and "password_unchanged" in same.text
    assert change(NEW).status_code == 204
    assert c.get("/api/auth/me").json()["password_change_due"] is False
    assert c.get("/api/strategies").status_code == 200
    assert c.post("/api/auth/consents", json={"kinds": ["terms"]}).status_code == 200


def test_a_deputy_changes_the_first_password_and_then_stops_trading(app, auth, admin):  # noqa: F811
    """Both short lists hold: the first password opens nothing (REQ-ACCT-AUTH-12),
    and their own opens the deputy's few routes only (REQ-OPS-ABS-2)."""
    person = {"email": "dora@example.com", "display_name": "Dora", "role": "deputy"}
    made = admin.post("/api/auth/users", json=person | {"password": PASSWORD})
    assert made.status_code == 201, made.text
    c = _client(app)
    c.headers.update(_sign_in(c, "dora@example.com")["csrf"])
    stop = {"scope": "global", "reason": "the owner is away"}

    def press():
        key = {"Idempotency-Key": uuid.uuid4().hex}
        return c.post("/api/halts/kill", json=stop, headers=key)

    for r in (c.get("/api/halts"), press()):
        assert r.status_code == 403 and r.json()["code"] == "password_change_required", r.text

    body = {"current_password": PASSWORD, "new_password": NEW}
    assert c.post("/api/auth/password", json=body).status_code == 204
    assert c.get("/api/portfolios").status_code == 403
    assert press().status_code == 201


def test_invite_a_person_and_sign_in_with_the_link(app, settings, auth, admin):  # noqa: F811
    mailer = FakeMailer(works=False)
    app.state.signup = signup_service(settings.state.path, auth, mailer)
    body = {"email": "ida@example.com", "display_name": "Ida", "role": "trader"}
    r = admin.post("/api/auth/users/invite", json=body)
    assert r.status_code == 201, r.text
    invite = r.json()
    assert invite["emailed"] is False and invite["user"]["invited"] is True
    token = invite["link"].split("#t=")[1]
    c = _client(app)
    ok = c.post("/api/auth/invite/accept", json={"token": token, "password": NEW})
    assert ok.status_code == 204, ok.text
    again = c.post("/api/auth/invite/accept", json={"token": token, "password": NEW})
    assert again.status_code == 400 and again.json()["code"] == "link_used"
    _sign_in(c, "ida@example.com", NEW)
    assert c.get("/api/auth/me").json()["password_change_due"] is False

    mailer.works = True
    sent = admin.post("/api/auth/users/invite", json=body | {"email": "o@example.com"}).json()
    assert sent["emailed"] is True and sent["link"] is None
    more = admin.post(f"/api/auth/users/{sent['user']['id']}/invite")
    assert more.status_code == 200 and len(mailer.sent) == 2
    gone = admin.post(f"/api/auth/users/{invite['user']['id']}/invite")
    assert gone.status_code == 409


def test_end_other_access_and_sessions_ask_for_a_fresh_code(app, settings):  # noqa: F811
    add_user(settings.state.path, "alice@example.com")
    with _client(app) as c:
        c.headers.update(_sign_in(c, "alice@example.com")["csrf"])
        token = c.post("/api/auth/tokens", json={"name": "t", "scopes": ["read"]})
        assert token.status_code == 201, token.text
        done = c.post("/api/auth/access/end", json={"api_tokens": True, "telegram": True})
        assert done.status_code == 200 and done.json() == {"api_tokens": 1, "telegram": False}

        old = (datetime.now(UTC) - timedelta(hours=1)).isoformat(timespec="seconds")
        with SqliteState(settings.state.path) as state:
            state.execute("UPDATE sessions SET mfa_verified_at = ?", [old])
        [mine] = c.get("/api/auth/sessions").json()["items"]
        for r in (
            c.post("/api/auth/access/end", json={"api_tokens": True}),
            c.post("/api/auth/sessions/sign-out-others"),
            c.delete(f"/api/auth/sessions/{mine['id']}"),
        ):
            assert r.status_code == 403 and r.json()["code"] == "step_up_required"


def _kept_answers(settings) -> str:
    """Every answer kept for a repeated Idempotency-Key, as one text."""
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT body FROM idempotency_keys WHERE body IS NOT NULL")
    return b" ".join(bytes(r["body"]) for r in rows).decode()


def test_a_one_time_secret_is_never_kept_for_a_repeat(app, settings, auth, admin):  # noqa: F811
    """The console sends a key with every POST. The answer of an invite, a
    new token or new recovery codes is shown once, so only the fact that the
    request ran is kept, and a repeat does not run it again."""
    app.state.signup = signup_service(settings.state.path, auth, FakeMailer(works=False))
    person = {"email": "ida@example.com", "display_name": "Ida", "role": "trader"}

    def post(path, key, body=None):
        return admin.post(path, json=body, headers={"Idempotency-Key": key})

    made = post("/api/auth/users/invite", "invite-1", person)
    assert made.status_code == 201, made.text
    link = made.json()["link"]
    again = post(f"/api/auth/users/{made.json()['user']['id']}/invite", "invite-2")
    token = post("/api/auth/tokens", "token-1", {"name": "t", "scopes": ["read"]})
    codes = post("/api/auth/recovery-codes", "codes-1")
    for r in (made, again, token, codes):
        assert r.is_success, r.text

    kept = _kept_answers(settings)
    for secret in (link, again.json()["link"], token.json()["token"]):
        assert secret.split("#t=")[-1] not in kept
    assert not any(code in kept for code in codes.json()["recovery_codes"])
    for r in (made, again, token, codes):
        assert r.headers["Cache-Control"] == "no-store"

    repeat = post("/api/auth/tokens", "token-1", {"name": "t", "scopes": ["read"]})
    assert repeat.status_code == 409 and repeat.json()["code"] == "conflict"
    assert len(admin.get("/api/auth/tokens").json()["items"]) == 1
    outcome = admin.get("/api/requests/token-1").json()
    assert (outcome["state"], outcome["status"], outcome["body"]) == ("done", 201, None)
    # A refusal holds no secret: it is kept and answered as before.
    refused = post("/api/auth/users/invite", "invite-3", person)
    assert refused.status_code == 409
    assert post("/api/auth/users/invite", "invite-3", person).json() == refused.json()
