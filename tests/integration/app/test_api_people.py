"""The people portal over HTTP (REQ-ACCT-PPL-1 to 12): who needs attention,
one person's page, the fixes, the audit rows and the privacy limits."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import Role
from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.auth import AuthService, AuthSettings
from stonks.notify.webpush import WebPushChannel
from stonks.people.base import PersonCheck
from stonks.people.registry import person_checks
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.signup.service import SignupService
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState
from tests.fakes.signup import FakeCaptcha, FakeMailer
from tests.integration.app.test_api import REMOTE
from tests.integration.app.test_api_signup import _sign_in
from tests.integration.auth.helpers import FAST_HASHER, add_user

BASE = "https://testserver"
PAT = "pat@example.com"
FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"


def _iso(**ago) -> str:
    return (datetime.now(UTC) - timedelta(**ago)).isoformat(timespec="seconds")


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def consent():
    return {}


@pytest.fixture
def app(settings, seeded, fake_source, consent, mailer):
    settings.api.allowed_hosts = ["testserver"]

    @contextmanager
    def factory():
        with SqliteState(settings.state.path) as state:
            yield state

    auth = AuthService(
        factory,
        settings=AuthSettings(),
        hasher=FAST_HASHER,
        box=SecretBox(KeyRing.parse(f"k1:{generate_key()}")),
        consent_versions=lambda: consent,
    )
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    application.state.signup = SignupService(
        factory,
        auth=auth,
        settings=SignupSettings,
        mailer=mailer,
        captcha=lambda s: FakeCaptcha(),
        publish=lambda state, event: None,
    )
    return application


@pytest.fixture
def client(app):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        yield c


@pytest.fixture
def db(settings):
    @contextmanager
    def open_state():
        with SqliteState(settings.state.path) as state:
            yield state

    return open_state


@pytest.fixture
def pat(settings, client):
    """Pat, with an authenticator, so a clean account has no problem."""
    user_id = add_user(settings.state.path, PAT)
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET mfa_enrolled_at = ? WHERE id = ?", [_iso(days=9), user_id])
    return user_id


@pytest.fixture
def admin(settings, client):
    add_user(settings.state.path, "boss@example.com", Role.ADMIN)
    return _sign_in(client, "boss@example.com")


def _person(client, user_id):
    resp = client.get(f"/api/people/{user_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _codes(person):
    return [p["code"] for p in person["problems"]]


# ---- the page ---------------------------------------------------------------------


def test_a_person_with_nothing_wrong_has_no_problem(client, admin, pat):
    person = _person(client, pat)
    assert person["id"] == pat and person["email"] == PAT and person["role"] == "trader"
    assert [p for p in person["problems"] if p["level"] != "note"] == []
    assert person["checks_failed"] == 0


def test_only_admins_open_the_portal(client, settings, pat, admin):
    assert client.get("/api/people/usr_nobody").status_code == 404
    add_user(settings.state.path, "kim@example.com", Role.TRADER)
    _sign_in(client, "kim@example.com")
    assert client.get(f"/api/people/{pat}").status_code == 403
    assert client.get("/api/people").status_code == 403


def test_each_opening_is_audited_and_so_is_the_list(client, admin, pat, db):
    client.get("/api/people")
    _person(client, pat)
    _person(client, pat)
    client.get("/api/people/usr_nobody")
    with db() as state:
        rows = state.sql("SELECT * FROM audit_log WHERE action = 'people.opened'")
    assert [(r["target_kind"], r["target_id"]) for r in rows] == [("user", pat)] * 2
    assert all(r["actor"].startswith("user:") and r["ip"] for r in rows)
    # The list names people too (REQ-ACCT-TEN-7). A page leaves its own row only.
    with db() as state:
        reads = state.sql("SELECT * FROM audit_log WHERE action LIKE 'admin.read.%'")
    assert [(r["action"], r["target_id"]) for r in reads] == [("admin.read.attention", None)]


def test_codes_turned_off_are_a_problem_that_blocks_sign_in(client, admin, pat, db):
    with db() as state:
        state.execute("UPDATE users SET mfa_locked_at = ? WHERE id = ?", [_iso(days=1), pat])
    [problem] = [p for p in _person(client, pat)["problems"] if p["level"] == "blocked"]
    assert problem["code"] == "codes_off" and "reset their authenticator app" in problem["fix"]


# ---- the health summary -----------------------------------------------------------


def test_each_problem_is_a_sentence_with_its_fix(client, admin, pat, db, consent):
    consent.update({"terms": 2, "privacy": 1, "risk": 1})
    with db() as state:
        state.execute("UPDATE users SET mfa_enrolled_at = NULL WHERE id = ?", [pat])
        for _ in range(5):
            state.execute(
                "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
                " VALUES (?, '10.0.0.9', 'password', 0, ?)",
                [PAT, _iso(minutes=2)],
            )
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, label, status, last_error,"
            " consecutive_failures, created_at, updated_at)"
            " VALUES ('con_1', ?, 'alpaca', 'U1234567 savings', 'error',"
            " 'account U1234567 refused', 1, ?, ?)",
            [pat, _iso(days=3), _iso(days=1)],
        )
        _job(state, pat, "job_a", "lab_run", "failed", "Not enough price history.")
    person = _person(client, pat)
    assert _codes(person)[0] == "sign_in_locked"  # what blocks sign-in comes first
    assert set(_codes(person)) >= {
        "sign_in_locked",
        "no_authenticator",
        "terms_not_accepted",
        "broker_sign_in_expired",
        "jobs_failed",
    }
    for p in person["problems"]:
        assert p["text"].endswith(".") and p["fix"].endswith(".")
    locked = person["problems"][0]
    assert locked["level"] == "blocked" and locked["action"] == "unlock"
    assert 1 <= locked["values"]["minutes"] <= 60


def test_a_self_made_account_with_no_confirmed_email(client, admin, pat, db, mailer):
    with db() as state:
        state.execute("UPDATE users SET origin = 'self' WHERE id = ?", [pat])
    [first, *_] = _person(client, pat)["problems"]
    assert (first["code"], first["action"]) == ("email_not_confirmed", "resend_confirmation")
    mailer.works = False
    [first, *_] = _person(client, pat)["problems"]
    assert first["code"] == "email_not_confirmed_no_mail" and first["action"] is None


def test_a_disabled_and_a_waiting_account(client, admin, pat, db):
    with db() as state:
        state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [pat])
    assert _codes(_person(client, pat))[0] == "account_disabled"
    with db() as state:
        state.execute(
            "UPDATE users SET status = 'active', origin = 'self', approval = 'pending',"
            " email_verified_at = ? WHERE id = ?",
            [_iso(days=1), pat],
        )
    assert _codes(_person(client, pat))[0] == "waiting_for_approval"


def test_a_deleted_account_shows_only_that(client, admin, pat, db):
    with db() as state:
        state.execute(
            "UPDATE users SET status = 'disabled', deleted_at = ?, mfa_enrolled_at = NULL"
            " WHERE id = ?",
            [_iso(days=1), pat],
        )
    person = _person(client, pat)
    assert _codes(person) == ["account_deleted"]
    assert person["problems"][0]["level"] == "note"


def test_a_broken_check_never_breaks_the_page(client, admin, pat, monkeypatch):
    check = next(iter(person_checks().values()))

    def boom(self, ctx, people):
        raise RuntimeError("no such table")

    monkeypatch.setattr(type(check), "find", boom)
    assert isinstance(check, PersonCheck)
    person = _person(client, pat)
    assert person["checks_failed"] == 1
    assert client.get("/api/people").status_code == 200


# ---- the list ---------------------------------------------------------------------


def test_the_list_says_who_needs_attention(client, settings, admin, pat, db):
    sam = add_user(settings.state.path, "sam@example.com")  # no authenticator yet
    with db() as state:
        _job(state, sam, "job_s", "lab_run", "failed", "Stopped.")
    rows = {r["user_id"]: r for r in client.get("/api/people").json()["items"]}
    assert rows[sam]["problems"] == 2 and rows[sam]["blocked"] is False
    assert pat not in rows  # nothing to fix: the list names only those who need a look


# ---- sign-ins, jobs, notifications, connections -----------------------------------


def _job(state, owner, job_id, kind, status, error, *, at=None):
    at = at or _iso(hours=3)
    state.execute(
        "INSERT INTO jobs (id, kind, params_json, status, error, error_detail, result_json,"
        " created_at, finished_at, owner_id)"
        " VALUES (?, ?, '{\"tickers\": [\"SECRETCO.US\"]}', ?, ?, 'KeyError: raw', '{\"pnl\": 9}',"
        " ?, ?, ?)",
        [job_id, kind, status, error, at, at, owner],
    )


def test_sign_ins_name_the_device_and_never_the_address(client, admin, pat, db):
    with db() as state:
        for i, revoked in enumerate([None, _iso(days=1)]):
            state.execute(
                "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
                " expires_at, mfa_verified_at, ip, user_agent, revoked_at)"
                " VALUES (?, ?, 'c', ?, ?, ?, ?, '8.8.4.4', ?, ?)",
                [f"hash{i}", pat, _iso(days=i + 1), _iso(hours=i + 1), _iso(days=-5),
                 _iso(days=i + 1), FIREFOX, revoked],
            )  # fmt: skip
        state.execute(
            "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
            " VALUES (?, '8.8.4.4', 'password', 0, ?)",
            [PAT, _iso(days=1)],
        )
    person = _person(client, pat)
    first, second = person["sign_ins"]
    assert first["device"] == "Firefox on Windows" and first["place"] == "Internet"
    assert first["signed_in"] is True and second["signed_in"] is False
    assert person["failed_tries"] == 1
    assert "8.8.4.4" not in json.dumps(person) and "hash0" not in json.dumps(person)


def test_failed_jobs_show_the_plain_error_only(client, admin, pat, db):
    with db() as state:
        _job(state, pat, "job_a", "lab_run", "failed", "Not enough price history.")
        _job(state, pat, "job_b", "lab_run", "succeeded", None)
        _job(state, pat, "job_c", "assistant_research", "failed", "Chat thing.")
        _job(state, pat, "job_old", "backtest", "failed", "Old.", at=_iso(days=30))
        _job(state, None, "job_x", "tick", "failed", "Not theirs.")
    [job] = _person(client, pat)["failed_jobs"]
    assert set(job) == {"id", "kind", "error", "failed_at"}
    assert job["id"] == "job_a" and job["error"] == "Not enough price history."


def test_notification_state_per_channel(client, admin, pat, db, monkeypatch):
    # As a server with push set up, without real keys: only its targets are read.
    push = object.__new__(WebPushChannel)
    push.public_key = "server-key"
    monkeypatch.setattr("stonks.app.people.build_channels", lambda settings: {"webpush": push})
    with db() as state:
        state.execute(
            "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth, created_at)"
            " VALUES ('psh_1', ?, 'https://push.example/SECRET', 'k', 'a', ?)",
            [pat, _iso(days=20)],
        )
        cur = state.execute(
            "INSERT INTO notification_outbox (user_id, category, level, urgency, title, body,"
            " created_at) VALUES (?, 'system', 'info', 'high', 'You sold SECRETCO', 'b', ?)",
            [pat, _iso(days=1)],
        )
        for status, target in (("dead", "psh_1"), ("sent", "psh_2")):
            state.execute(
                "INSERT INTO notification_deliveries (notification_id, user_id, channel,"
                " target_id, status, next_attempt_at, last_error, sent_at, created_at, updated_at)"
                " VALUES (?, ?, 'webpush', ?, ?, ?, 'https://push.example/SECRET 500', ?, ?, ?)",
                [cur.lastrowid, pat, target, status, _iso(days=1),
                 _iso(days=1) if status == "sent" else None, _iso(days=1), _iso(days=1)],
            )  # fmt: skip
    person = _person(client, pat)
    [push] = [c for c in person["channels"] if c["channel"] == "webpush"]
    assert push["targets"] == 1 and push["failed"] == 1 and push["last_sent_at"]
    assert "notifications_failing" in _codes(person)


def test_the_page_never_holds_private_things(client, admin, pat, db):
    with db() as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, label, status, last_error,"
            " external_user_id, created_at, updated_at)"
            " VALUES ('con_1', ?, 'alpaca', 'U1234567 savings', 'error', 'U1234567', 'ext9', ?, ?)",
            [pat, _iso(days=3), _iso(days=1)],
        )
        _job(state, pat, "job_a", "backtest", "failed", "Stopped.")
    person = _person(client, pat)
    text = json.dumps(person)
    for secret in ("U1234567", "ext9", "SECRETCO", "KeyError", "pnl", "password", "con_1"):
        assert secret not in text, secret
    [conn] = person["connections"]
    assert set(conn) == {"broker", "state", "last_sync_at"}
    assert conn["broker"] == "Alpaca" and conn["state"] == "sign_in_expired"
    assert set(person) == {
        "id", "email", "display_name", "role", "status", "origin", "approval", "mfa_enrolled",
        "created_at", "last_login_at", "deleted_at", "problems", "checks_failed", "sign_ins",
        "failed_tries", "failed_jobs", "channels", "connections", "window_days",
    }  # fmt: skip


def test_no_route_acts_as_someone_else_or_grants_real_money(app):
    paths = [p for p in app.openapi()["paths"] if p.startswith("/api/people")]
    assert sorted(paths) == [
        "/api/people",
        "/api/people/{user_id}",
        "/api/people/{user_id}/confirmation-email",
        "/api/people/{user_id}/sign-out",
        "/api/people/{user_id}/test-notification",
        "/api/people/{user_id}/unlock",
    ]


# ---- the fixes --------------------------------------------------------------------


def test_unlock_and_sign_out(client, admin, pat, db):
    with db() as state:
        for _ in range(5):
            state.execute(
                "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
                " VALUES (?, '10.0.0.9', 'password', 0, ?)",
                [PAT, _iso(minutes=2)],
            )
        state.execute(
            "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
            " expires_at, mfa_verified_at) VALUES ('h', ?, 'c', ?, ?, ?, ?)",
            [pat, _iso(hours=2), _iso(hours=1), _iso(days=-5), _iso(hours=2)],
        )
    assert "sign_in_locked" in _codes(_person(client, pat))
    assert client.post(f"/api/people/{pat}/unlock", headers=admin).json() == {"cleared": 5}
    done = client.post(f"/api/people/{pat}/sign-out", headers=admin)
    assert done.json() == {"signed_out": 1}
    person = _person(client, pat)
    assert "sign_in_locked" not in _codes(person)
    assert [s["signed_in"] for s in person["sign_ins"]] == [False]


def test_an_address_locked_by_someone_else_is_named_and_unlocked(client, admin, pat, db):
    with db() as state:
        for email, tries in (("sam@example.com", 5), (PAT, 1)):
            for _ in range(tries):
                state.execute(
                    "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
                    " VALUES (?, '10.0.0.7', 'password', 0, ?)",
                    [email, _iso(minutes=2)],
                )
    first = _person(client, pat)["problems"][0]
    assert (first["code"], first["level"], first["action"]) == (
        "address_locked",
        "blocked",
        "unlock",
    )
    assert client.post(f"/api/people/{pat}/unlock", headers=admin).json() == {"cleared": 6}
    assert "address_locked" not in _codes(_person(client, pat))


def test_a_new_confirmation_email(client, admin, pat, db, mailer):
    url = f"/api/people/{pat}/confirmation-email"
    assert client.post(url, headers=admin).status_code == 409  # nothing to confirm
    with db() as state:
        state.execute("UPDATE users SET origin = 'self' WHERE id = ?", [pat])
    assert client.post(url, headers=admin).status_code == 204
    assert mailer.last("verify").to == PAT
    with db() as state:
        [row] = state.sql("SELECT * FROM audit_log WHERE action = 'people.confirmation_email'")
    assert row["target_id"] == pat and PAT not in row["details_json"]
    mailer.works = False
    resp = client.post(url, headers=admin)
    assert resp.status_code in (409, 503) and "email" in resp.json()["detail"].lower()


def test_the_email_limit_is_said_plainly(client, admin, pat, db, app):
    app.state.signup._settings = lambda: SignupSettings(emails_per_address_per_hour=1)
    with db() as state:
        state.execute("UPDATE users SET origin = 'self' WHERE id = ?", [pat])
    url = f"/api/people/{pat}/confirmation-email"
    assert client.post(url, headers=admin).status_code == 204
    assert client.post(url, headers=admin).status_code == 429


def test_a_test_notification_reaches_the_person(client, admin, pat, db):
    resp = client.post(f"/api/people/{pat}/test-notification", headers=admin)
    assert resp.status_code == 200, resp.text
    assert set(resp.json()) == {"deliveries"}
    with db() as state:
        [row] = state.sql("SELECT * FROM alerts WHERE user_id = ?", [pat])
        assert "admin" in row["message"]
        [audit] = state.sql("SELECT * FROM audit_log WHERE action = 'people.test_notification'")
    assert audit["target_id"] == pat
    again = client.post(f"/api/people/{pat}/test-notification", headers=admin)
    assert again.status_code == 429


def test_fixes_that_change_an_account_need_a_fresh_code(client, admin, pat, db):
    with db() as state:
        state.execute("UPDATE sessions SET mfa_verified_at = ?", [_iso(hours=5)])
    for path in ("unlock", "sign-out"):
        resp = client.post(f"/api/people/{pat}/{path}", headers=admin)
        assert resp.status_code == 403 and resp.json()["code"] == "step_up_required"
    ok = client.post(f"/api/people/{pat}/test-notification", headers=admin)
    assert ok.status_code == 200
