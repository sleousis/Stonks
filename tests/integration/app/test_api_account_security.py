"""The session list and sign out everywhere (REQ-UX-SEC-3) and the admin
audit log (REQ-UX-AUDIT-2) over HTTP."""

from __future__ import annotations

import csv
import io

from stonks.accounts import Role
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.store.state import SqliteState
from tests.integration.app.test_api_auth import (  # noqa: F401 - fixtures
    _clean_fakes,
    _client,
    _sign_in,
    app,
    auth,
    box,
    remote,
)
from tests.integration.auth.helpers import PASSWORD, add_user


def test_session_list_and_sign_out_everywhere(app, settings):  # noqa: F811
    add_user(settings.state.path, "alice@example.com")
    with _client(app) as laptop, _client(app) as phone:
        s = _sign_in(laptop, "alice@example.com")
        # The phone signs in with a recovery code (already enrolled).
        body = phone.post(
            "/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD}
        ).json()
        done = phone.post(
            "/api/auth/mfa/verify",
            json={"recovery_code": s["codes"][0]},
            headers={"X-CSRF-Token": body["csrf_token"]},
        )
        assert done.status_code == 200, done.text

        page = laptop.get("/api/auth/sessions").json()
        assert page["total"] == 2
        assert sum(1 for item in page["items"] if item["current"]) == 1
        assert {"device", "place", "last_seen_at", "ip"} <= set(page["items"][0])

        # Unsafe: the CSRF header is needed.
        assert laptop.post("/api/auth/sessions/sign-out-others").status_code == 403
        resp = laptop.post("/api/auth/sessions/sign-out-others", headers=s["csrf"])
        assert resp.status_code == 200 and resp.json() == {"signed_out": 1}
        assert phone.get("/api/auth/me").status_code == 401
        assert laptop.get("/api/auth/me").status_code == 200
        assert laptop.get("/api/auth/sessions").json()["total"] == 1


def test_sign_out_one_session_by_id(app, settings):  # noqa: F811
    add_user(settings.state.path, "alice@example.com")
    with _client(app) as laptop:
        s = _sign_in(laptop, "alice@example.com")
        [mine] = laptop.get("/api/auth/sessions").json()["items"]
        assert laptop.delete("/api/auth/sessions/nope", headers=s["csrf"]).status_code == 404
        resp = laptop.delete(f"/api/auth/sessions/{mine['id']}", headers=s["csrf"])
        assert resp.status_code == 204
        assert laptop.get("/api/auth/me").status_code == 401


def test_the_app_wires_security_notices(settings, seeded, fake_source):
    """The app's AuthService sends notices through the notification router
    (the feed, Web Push, Telegram); the router path is covered in
    tests/integration/auth/test_security_notices.py."""
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    assert Services.create(ctx).auth._notifier is not None


def test_audit_log_is_admin_only_and_filters_and_exports(app, settings):  # noqa: F811
    admin = add_user(settings.state.path, "root@example.com", role=Role.ADMIN)
    trader = add_user(settings.state.path, "alice@example.com")
    with _client(app) as t:
        _sign_in(t, "alice@example.com")
        assert t.get("/api/audit").status_code == 403
        assert t.get("/api/audit/export").status_code == 403
    with _client(app) as a:
        _sign_in(a, "root@example.com")
        page = a.get("/api/audit", params={"user_id": trader}).json()
        assert page["total"] >= 2
        assert {i["actor"] for i in page["items"]} == {f"user:{trader}"}
        assert page["items"][0]["actor_name"] == "alice"
        assert {i["target_name"] for i in page["items"] if i["target_kind"] == "user"} == {"alice"}
        ids = [i["id"] for i in page["items"]]
        assert ids == sorted(ids, reverse=True)

        prefixed = a.get("/api/audit", params={"action": "auth.mfa."}).json()
        assert prefixed["total"] >= 2
        assert all(i["action"].startswith("auth.mfa.") for i in prefixed["items"])
        exact = a.get("/api/audit", params={"action": "auth.mfa.enrol"}).json()
        assert {i["action"] for i in exact["items"]} == {"auth.mfa.enrol"}

        none = a.get("/api/audit", params={"since": "2001-01-01", "until": "2001-01-02"})
        assert none.json()["total"] == 0
        bad = a.get("/api/audit", params={"since": "2026-02-01", "until": "2026-01-01"})
        assert bad.status_code == 422

        facets = a.get("/api/audit/facets").json()
        assert "auth.mfa.enrol" in facets["actions"] and "user" in facets["target_kinds"]

        csv_resp = a.get("/api/audit/export", params={"user_id": admin})
        assert csv_resp.status_code == 200
        assert csv_resp.headers["content-type"].startswith("text/csv")
        rows = list(csv.reader(io.StringIO(csv_resp.text)))
        assert rows[0][:5] == ["id", "created_at", "actor", "actor_name", "action"]
        assert len(rows) > 1 and all(r[2] == f"user:{admin}" for r in rows[1:])


def test_audit_export_quotes_formula_cells(app, settings):  # noqa: F811
    add_user(settings.state.path, "root@example.com", role=Role.ADMIN)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO audit_log (actor, action, target_kind, target_id, details_json,"
            " created_at) VALUES ('service:test', 'x.y', 'thing', '=HYPERLINK(1)', '{}',"
            " '2026-12-01T00:00:00+00:00')"
        )
    with _client(app) as a:
        _sign_in(a, "root@example.com")
        text = a.get("/api/audit/export", params={"action": "x.y"}).text
    assert "'=HYPERLINK(1)" in text
