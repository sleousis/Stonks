"""Open sign-up over HTTP: the public routes, the sign-in gate codes,
consent enforcement on unsafe requests, paper trading for viewers, the
admin approval routes and the person's own account routes."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime

import pyotp
import pytest
from fastapi.testclient import TestClient

from stonks.accounts import Role
from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.auth import AuthService, AuthSettings
from stonks.auth.notices import configured_notifier
from stonks.connections.ratelimit import reset_limiters
from stonks.notify.settings import NotifySettings
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.signup.service import SignupService
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState
from tests.fakes.signup import FakeCaptcha, FakeMailer
from tests.integration.app.console_keys import like_the_console
from tests.integration.app.test_api import REMOTE
from tests.integration.auth.helpers import FAST_HASHER, PASSWORD, add_user

BASE = "https://testserver"
VERSIONS = {"terms": 1, "privacy": 1, "risk": 1}


@pytest.fixture(autouse=True)
def _limits():
    reset_limiters()
    yield
    reset_limiters()


@pytest.fixture
def cfg():
    return SignupSettings()


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def consent():
    """The legal versions the server asks for (empty: none due)."""
    return {}


@pytest.fixture
def auth(settings, seeded, consent) -> AuthService:
    @contextmanager
    def factory():
        with SqliteState(settings.state.path) as state:
            yield state

    return AuthService(
        factory,
        settings=AuthSettings(),
        hasher=FAST_HASHER,
        box=SecretBox(KeyRing.parse(f"k1:{generate_key()}")),
        legacy_token=lambda: None,
        clock=lambda: datetime.now(UTC),
        consent_versions=lambda: consent,
        notifier=configured_notifier(NotifySettings()),
    )


@pytest.fixture
def app(settings, seeded, fake_source, auth, cfg, mailer):
    settings.api.allowed_hosts = ["testserver"]
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth

    @contextmanager
    def factory():
        with SqliteState(settings.state.path) as state:
            yield state

    application.state.signup = SignupService(
        factory,
        auth=auth,
        settings=lambda: cfg,
        mailer=mailer,
        captcha=lambda s: FakeCaptcha(),
        publish=lambda state, event: None,
    )
    return application


@pytest.fixture
def client(app):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        yield c


def _body(email="new@example.com", **kw):
    return {
        "email": email,
        "display_name": "New Person",
        "password": PASSWORD,
        "accept_terms": True,
        "accept_risk": True,
    } | kw


def _sign_in(client: TestClient, email: str) -> dict[str, str]:
    like_the_console(client)
    resp = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    csrf = {"X-CSRF-Token": resp.json()["csrf_token"]}
    secret = client.post("/api/auth/mfa/enrol", headers=csrf).json()["secret"]
    done = client.post(
        "/api/auth/mfa/enrol/confirm", json={"code": pyotp.TOTP(secret).now()}, headers=csrf
    )
    assert done.status_code == 200, done.text
    return {"X-CSRF-Token": done.json()["csrf_token"]}


# ---- public routes -----------------------------------------------------------------


def test_the_public_config_needs_no_sign_in(client):
    resp = client.get("/api/auth/signup")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "open" and body["email_available"] is True
    assert body["captcha"] == {"provider": "none", "site_key": ""}
    assert body["versions"] == VERSIONS and body["password"]["min"] == 12
    legal = client.get("/api/auth/legal/terms").json()
    assert legal["kind"] == "terms" and legal["version"] == 1 and legal["text"]


def test_the_contact_address_is_public_and_comes_from_the_setting(client, cfg):
    """REQ-QUAL-COMP-7: no sign-in, and never an address from the repository."""
    resp = client.get("/api/auth/contact")
    assert resp.status_code == 200 and resp.json() == {"email": None}
    cfg.contact_email = "help@example.com"
    assert client.get("/api/auth/contact").json() == {"email": "help@example.com"}


@pytest.mark.parametrize("kind", ["terms", "privacy", "risk"])
def test_every_notice_is_readable_without_signing_in(client, kind):
    resp = client.get(f"/api/auth/legal/{kind}")
    assert resp.status_code == 200 and resp.json()["text"]


def test_the_privacy_notice_says_what_the_law_asks_for(client, cfg):
    """REQ-QUAL-PRIV-1: basis, retention, processors, rights, controller."""
    text = client.get("/api/auth/legal/privacy").json()["text"]
    for heading in (
        "Who is responsible",
        "What we keep",
        "Why, and the legal basis",
        "How long we keep it",
        "Who else gets data",
        "Your rights",
    ):
        assert f"## {heading}\n" in text
    for word in ("data controller", "Article 6(1)(b)", "Article 6(1)(f)", "90 days", "10 years"):
        assert word in text
    for processor in ("Email provider", "Push service", "Telegram", "broker", "Data vendors"):
        assert processor in text
    assert "{contact}" not in text and "@" not in text
    cfg.contact_email = "help@example.com"
    named = client.get("/api/auth/legal/privacy").json()["text"]
    assert "Write to them at help@example.com." in named


def test_the_notice_names_the_retention_periods_in_the_settings():
    from stonks.retention.settings import RetentionSettings
    from stonks.signup.legal import legal_text

    keep, text = RetentionSettings(), legal_text("privacy")
    assert f"for {keep.dormant_months} months gets a warning" in text
    assert f"deleted {keep.dormant_grace_days} days later" in text
    assert f"log files: {keep.log_days} days" in text
    assert f"ended sessions: {keep.sign_in_days} days" in text
    assert f"at least {keep.records_years} years" in text


def test_sign_up_confirm_then_sign_in(client, mailer):
    resp = client.post("/api/auth/signup", json=_body())
    assert resp.status_code == 202 and resp.json() == {"status": "check_email"}
    blocked = client.post(
        "/api/auth/login", json={"email": "new@example.com", "password": PASSWORD}
    )
    assert blocked.status_code == 403 and blocked.json()["code"] == "email_unverified"

    token = mailer.last("verify").token()
    ok = client.post("/api/auth/signup/verify", json={"token": token})
    assert ok.status_code == 200 and ok.json() == {"status": "verified"}
    again = client.post("/api/auth/signup/verify", json={"token": token})
    assert again.status_code == 400 and again.json()["code"] == "link_used"
    _sign_in(client, "new@example.com")


def test_a_known_address_gets_the_same_answer(client, settings):
    add_user(settings.state.path, "known@example.com")
    resp = client.post("/api/auth/signup", json=_body("known@example.com"))
    assert resp.status_code == 202 and resp.json() == {"status": "check_email"}


def test_field_errors_carry_codes(client):
    resp = client.post("/api/auth/signup", json=_body(password="short"))
    assert resp.status_code == 422
    assert resp.json()["errors"][0] == {
        "field": "password",
        "code": "password_too_short",
        "message": resp.json()["errors"][0]["message"],
    }


def test_closed_sign_up_is_403(client, cfg):
    cfg.mode = "closed"
    resp = client.post("/api/auth/signup", json=_body())
    assert resp.status_code == 403 and resp.json()["code"] == "signup_closed"


def test_resend_and_forgot_always_answer_202(client):
    for path in ("/api/auth/signup/resend", "/api/auth/password/forgot"):
        resp = client.post(path, json={"email": "nobody@example.com"})
        assert resp.status_code == 202 and resp.json() == {"accepted": True}


def test_reset_by_link(client, settings, mailer):
    add_user(settings.state.path, "r@example.com")
    client.post("/api/auth/password/forgot", json={"email": "r@example.com"})
    token = mailer.last("reset").token()
    resp = client.post(
        "/api/auth/password/reset", json={"token": token, "password": "a whole new passphrase"}
    )
    assert resp.status_code == 204
    old = client.post("/api/auth/login", json={"email": "r@example.com", "password": PASSWORD})
    assert old.status_code == 401


def test_lost_second_factor_over_http(client, settings, mailer):
    email = "lost@example.com"
    add_user(settings.state.path, email)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE users SET origin = 'self', email_verified_at = created_at WHERE email = ?",
            [email],
        )
    csrf = _sign_in(client, email)
    client.post("/api/auth/logout", headers=csrf)
    login = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert login.json()["next_step"] == "verify"
    asked = client.post(
        "/api/auth/mfa/recovery", headers={"X-CSRF-Token": login.json()["csrf_token"]}
    )
    assert asked.status_code == 202, asked.text
    token = mailer.last("recovery").token()
    done = client.post("/api/auth/mfa/recovery/confirm", json={"token": token})
    assert done.status_code == 200 and done.json()["due_at"]
    again = client.post("/api/auth/mfa/recovery/confirm", json={"token": token})
    assert again.status_code == 400 and again.json()["code"] == "link_used"


def test_a_reset_by_link_asks_for_the_second_factor(client, settings, mailer):
    email = "factor@example.com"
    add_user(settings.state.path, email)
    _sign_in(client, email)
    client.post("/api/auth/password/forgot", json={"email": email})
    token = mailer.last("reset").token()
    resp = client.post(
        "/api/auth/password/reset", json={"token": token, "password": "a whole new passphrase"}
    )
    assert resp.status_code == 401 and resp.json()["code"] == "second_factor_required"
    # An account an admin made asks the admin instead.
    lost = client.post("/api/auth/password/reset/lost-factor", json={"token": token})
    assert lost.status_code == 409


# ---- consent ---------------------------------------------------------------------------


def test_unsafe_requests_wait_for_consent(client, settings, consent):
    consent.update(VERSIONS)
    add_user(settings.state.path, "c@example.com", Role.TRADER)
    csrf = _sign_in(client, "c@example.com")
    me = client.get("/api/auth/consents")
    assert me.status_code == 200 and all(c["due"] for c in me.json())
    refused = client.post("/api/portfolios", json={"name": "Mine"}, headers=csrf)
    assert refused.status_code == 403 and refused.json()["code"] == "consent_required"
    ok = client.post(
        "/api/auth/consents", json={"kinds": ["terms", "privacy", "risk"]}, headers=csrf
    )
    assert ok.status_code == 200 and not any(c["due"] for c in ok.json())
    made = client.post("/api/portfolios", json={"name": "Mine"}, headers=csrf)
    assert made.status_code == 201, made.text


# ---- paper trading for viewers ----------------------------------------------------------


def test_a_viewer_opens_a_paper_portfolio(client, settings):
    add_user(settings.state.path, "v@example.com", Role.VIEWER)
    csrf = _sign_in(client, "v@example.com")
    made = client.post("/api/portfolios", json={"name": "Practice"}, headers=csrf)
    assert made.status_code == 201, made.text


# ---- admin and own account ----------------------------------------------------------------


def test_admin_sees_and_approves_a_waiting_account(client, settings, mailer):
    mailer.works = False
    resp = client.post("/api/auth/signup", json=_body("wait@example.com"))
    assert resp.json() == {"status": "awaiting_approval"}
    add_user(settings.state.path, "boss@example.com", Role.ADMIN)
    csrf = _sign_in(client, "boss@example.com")
    assert client.get("/api/auth/signups/pending").json() == {"count": 1}
    rows = client.get("/api/auth/users", params={"origin": "self"}).json()["items"]
    (row,) = rows
    assert row["approval"] == "pending" and row["origin"] == "self"
    done = client.post(f"/api/auth/users/{row['id']}/approve", headers=csrf)
    assert done.status_code == 200, done.text
    assert done.json()["approval"] == "approved"
    assert client.get("/api/auth/signups/pending").json() == {"count": 0}


def test_my_quotas_and_deletion_check(client, settings):
    add_user(settings.state.path, "q@example.com", Role.TRADER)
    _sign_in(client, "q@example.com")
    quotas = {q["kind"]: q for q in client.get("/api/account/quotas").json()}
    # Owner S6: no per-person quotas by default.
    assert quotas["lab_jobs_per_day"]["limit"] is None
    check = client.get("/api/account/deletion").json()
    assert check == {
        "portfolios": [],
        "last_admin": False,
        "stays_at_broker": [],
        "grace_days": 7,
    }


def _delete(confirm: str = "DELETE") -> dict[str, str]:
    return {"confirm": confirm, "password": PASSWORD}


def test_deleting_my_account_signs_me_out_and_revokes_every_way_in(client, settings):
    """REQ-QUAL-OPEN-15, REQ-ACCT-REG-9 over HTTP: typed DELETE, the
    password and a fresh second factor; the session, tokens, devices and
    Telegram link are gone at once. Signing in again keeps the account."""
    uid = add_user(settings.state.path, "gone@example.com", Role.TRADER)
    csrf = _sign_in(client, "gone@example.com")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at)"
            " VALUES ('tok_g', ?, 'laptop', 'hg', 'read', '2026-12-01T00:00:00+00:00')",
            [uid],
        )
        state.execute(
            "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth, created_at)"
            " VALUES ('push_g', ?, 'https://push.example/g', 'k', 'a', '2026-12-01')",
            [uid],
        )
        state.execute(
            "INSERT INTO telegram_links (chat_id, user_id, linked_at) VALUES ('42', ?, '2026-12-01')",
            [uid],
        )
    wrong = client.request("DELETE", "/api/account", json=_delete("delete"), headers=csrf)
    assert wrong.status_code == 422
    guess = {"confirm": "DELETE", "password": "not my password"}
    wrong = client.request("DELETE", "/api/account", json=guess, headers=csrf)
    assert wrong.status_code == 422 and wrong.json()["errors"][0]["field"] == "password"
    done = client.request("DELETE", "/api/account", json=_delete(), headers=csrf)
    assert done.status_code == 204, done.text
    assert client.get("/api/account/quotas").status_code == 401  # signed out
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT revoked_at FROM api_tokens WHERE id = 'tok_g'")[0][0]
        live = "SELECT 1 FROM sessions WHERE user_id = ? AND revoked_at IS NULL"
        assert state.sql(live, [uid]) == []
        for table in ("push_subscriptions", "telegram_links"):
            rows = state.sql(f"SELECT 1 FROM {table} WHERE user_id = ?", [uid])
            assert rows == [], table
        row = state.sql("SELECT email, deletion_due_at FROM users WHERE id = ?", [uid])[0]
        assert row["email"] == "gone@example.com" and row["deletion_due_at"]
        # The helper enrols an authenticator each time.
        state.execute(
            "UPDATE users SET totp_secret_enc = NULL, mfa_enrolled_at = NULL,"
            " totp_last_step = NULL WHERE id = ?",
            [uid],
        )
        due = row["deletion_due_at"]
    # REQ-UX-STATE-5: the password alone keeps nothing. It says the day, so
    # the sign-in page can ask before the second factor keeps the account.
    asked = client.post("/api/auth/login", json={"email": "gone@example.com", "password": PASSWORD})
    assert asked.status_code == 200, asked.text
    assert datetime.fromisoformat(asked.json()["deletion_due_at"]) == datetime.fromisoformat(due)
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT deletion_due_at FROM users WHERE id = ?", [uid])[0][0] == due
    _sign_in(client, "gone@example.com")
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT deletion_due_at FROM users WHERE id = ?", [uid])[0][0] is None
        title = state.sql("SELECT title FROM alerts WHERE user_id = ? ORDER BY id DESC", [uid])
        assert "Your account stays" in [r[0] for r in title]


def test_a_live_portfolio_blocks_deleting_my_account(client, settings):
    """REQ-QUAL-OPEN-16 over HTTP: 409 live_portfolio naming the book."""
    uid = add_user(settings.state.path, "live@example.com", Role.TRADER)
    csrf = _sign_in(client, "live@example.com")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
            " VALUES ('pf_live', ?, 'IBKR', 'broker', '2026-12-01')",
            [uid],
        )
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id) VALUES ('o_live', 'AAPL.US', 'buy', 1,"
            " 'limit', 'pending', '2026-12-01', '2026-12-01', 'pf_live')"
        )
    check = client.get("/api/account/deletion").json()
    assert [p["id"] for p in check["portfolios"]] == ["pf_live"]
    resp = client.request("DELETE", "/api/account", json=_delete(), headers=csrf)
    assert resp.status_code == 409 and resp.json()["code"] == "live_portfolio"
    assert resp.json()["blockers"] == ["IBKR (sim_paper)"]


def test_an_admin_deletes_an_account_only_with_a_reason(client, settings):
    """REQ-BOOKS-SEC-4: the reason is required and kept in the audit row."""
    uid = add_user(settings.state.path, "old@example.com", Role.TRADER)
    add_user(settings.state.path, "boss@example.com", Role.ADMIN)
    csrf = _sign_in(client, "boss@example.com")
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [uid])
    missing = client.delete(f"/api/auth/users/{uid}", headers=csrf)
    assert missing.status_code == 422
    done = client.delete(
        f"/api/auth/users/{uid}", params={"reason": "asked by email"}, headers=csrf
    )
    assert done.status_code == 200, done.text
    assert done.json() == {"result": "erased"}
    with SqliteState(settings.state.path) as state:
        row = state.sql("SELECT details_json FROM audit_log WHERE action = 'account.deleted'")[0]
    assert "asked by email" in row["details_json"]


def test_a_quota_answers_429_with_its_use(client, settings):
    settings.accounts.quotas.price_alerts_active = 0
    add_user(settings.state.path, "p@example.com", Role.TRADER)
    csrf = _sign_in(client, "p@example.com")
    resp = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_above", "ticker": "UP.US", "level": 100.0},
        headers=csrf,
    )
    assert resp.status_code == 429 and resp.json()["code"] == "quota_exceeded"
    (err,) = resp.json()["errors"]
    assert (err["field"], err["used"], err["limit"]) == ("price_alerts_active", 0, 0)
    assert "Retry-After" not in resp.headers  # a standing limit, no reset time


def test_paper_portfolios_have_a_quota(client, settings):
    """Security review M5: every book runs in the production tick, so one
    person can't open them without end."""
    settings.accounts.quotas.portfolios_active = 1
    add_user(settings.state.path, "pf@example.com", Role.VIEWER)
    csrf = _sign_in(client, "pf@example.com")
    first = client.post("/api/portfolios", json={"name": "One"}, headers=csrf)
    assert first.status_code in (200, 201), first.text
    second = client.post("/api/portfolios", json={"name": "Two"}, headers=csrf)
    assert second.status_code == 429 and second.json()["code"] == "quota_exceeded"
    (err,) = second.json()["errors"]
    assert (err["field"], err["used"], err["limit"]) == ("portfolios_active", 1, 1)
    kinds = {q["kind"] for q in client.get("/api/account/quotas").json()}
    assert {"portfolios_active", "subscriptions_active"} <= kinds


# ---- real money (REQ-ACCT-REG-5, REQ-ACCT-REG-20) ---------------------------------------


def test_a_new_account_reaches_real_money_without_an_admin(client, settings, mailer):
    """Owner S10: the person clears every check, and no route grants or
    takes back real money. An admin only sees what is still missing."""
    client.post("/api/auth/signup", json=_body("fam@example.com"))
    client.post("/api/auth/signup/verify", json={"token": mailer.last("verify").token()})
    csrf = _sign_in(client, "fam@example.com")
    assert client.get("/api/auth/me").json()["role"] == "trader"
    made = client.post("/api/portfolios", json={"name": "Practice"}, headers=csrf)
    assert made.status_code == 201, made.text
    mine = client.get("/api/auth/me/real-money").json()
    assert mine == {"user_id": mine["user_id"], "unlocked": True, "blockers": []}
    url = f"/api/auth/users/{mine['user_id']}/real-money"
    assert client.get(url).status_code == 403
    client.post("/api/auth/logout", headers=csrf)

    boss_id = add_user(settings.state.path, "boss@example.com", Role.ADMIN)
    boss = _sign_in(client, "boss@example.com")
    assert client.get(url).json() == mine
    gone = client.put(url, json={"granted": False, "reason": "not now"}, headers=boss)
    assert gone.status_code == 405
    own = client.get(f"/api/auth/users/{boss_id}/real-money").json()
    assert own["blockers"] == ["accept the terms and the risk notice"]


# ---- security.txt (REQ-QUAL-SEC-17, RFC 9116) ---------------------------------------


def _fields(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition(": ")
            out.setdefault(name, []).append(value)
    return out


def test_security_txt_names_a_contact_and_a_policy_without_signing_in(client, cfg):
    resp = client.get("/.well-known/security.txt")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "text/plain; charset=utf-8"
    fields = _fields(resp.text)
    # With no address set, the project's private advisory form is the contact.
    assert fields["Contact"] == ["https://github.com/sleousis/Stonks/security/advisories/new"]
    assert fields["Policy"] == ["https://github.com/sleousis/Stonks/blob/main/SECURITY.md"]
    assert fields["Preferred-Languages"] == ["en, el"]
    expires = datetime.fromisoformat(fields["Expires"][0])
    days = (expires - datetime.now(UTC)).days
    # RFC 9116 asks for less than a year ahead.
    assert 30 < days < 365
    assert "@" not in resp.text

    cfg.contact_email = "help@example.com"
    fields = _fields(client.get("/.well-known/security.txt").text)
    # The admin's own address comes first, from the same setting as the contact page.
    assert fields["Contact"][0] == "mailto:help@example.com"
    assert len(fields["Contact"]) == 2


def test_security_txt_also_answers_at_the_old_path(client):
    """RFC 9116 section 3: /security.txt may redirect to the well-known one."""
    resp = client.get("/security.txt", follow_redirects=False)
    assert resp.status_code in (301, 308)
    assert resp.headers["location"] == "/.well-known/security.txt"
