"""SignupService over a real state file: open, approval and closed modes,
the same answer for known and new addresses, links, approval, password
reset, cleanup and the sign-in gate (docs/design/open-signup.md)."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from stonks.accounts import Role
from stonks.app.errors import ConflictError, FieldError, RateLimitedError
from stonks.auth import InvalidCredentials
from stonks.auth.errors import AccountNotReady
from stonks.signup.errors import CaptchaFailed, EmailUnavailable, LinkRefused, SignupClosed
from stonks.signup.service import SignupService
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState
from tests.fakes.signup import FakeCaptcha, FakeMailer
from tests.integration.auth.helpers import (
    PASSWORD,
    Clock,
    add_user,
    make_service,
    session_principal,
)

EMAIL = "ada@example.com"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def cfg():
    return SignupSettings()


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def captcha():
    return FakeCaptcha()


@pytest.fixture
def auth(db, clock):
    return make_service(db, clock=clock)


@pytest.fixture
def published():
    return []


@pytest.fixture
def svc(db, clock, cfg, mailer, captcha, auth, published):
    @contextmanager
    def factory():
        with SqliteState(db) as state:
            yield state

    return SignupService(
        factory,
        auth=auth,
        settings=lambda: cfg,
        mailer=mailer,
        captcha=lambda s: captcha,
        publish=lambda state, event: published.append(event),
        clock=clock,
        data_dir=lambda: db.parent,
    )


def _sign_up(svc, email=EMAIL, password=PASSWORD, ip="10.0.0.1", **kw):
    args = {
        "email": email,
        "display_name": "Ada Lovelace",
        "password": password,
        "accept_terms": True,
        "accept_risk": True,
        "ip": ip,
    }
    return svc.sign_up(**(args | kw))


def _users(db):
    with SqliteState(db) as state:
        return [dict(r) for r in state.sql("SELECT * FROM users WHERE origin = 'self'")]


def _actions(db):
    with SqliteState(db) as state:
        return [r["action"] for r in state.sql("SELECT action FROM audit_log ORDER BY id")]


# ---- open mode ------------------------------------------------------------------


def test_open_sign_up_sends_a_link_and_sign_in_waits_for_it(svc, db, auth, mailer):
    assert _sign_up(svc) == "check_email"
    (user,) = _users(db)
    assert user["role"] == "trader" and user["approval"] is None  # Owner S1
    assert user["email_verified_at"] is None
    sent = mailer.last("verify")
    assert sent.to == EMAIL and sent.email.subject == "Confirm your Stonks email"
    with pytest.raises(AccountNotReady) as exc:
        auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    assert exc.value.code == "email_unverified"

    assert svc.confirm_email(sent.token()) == "verified"
    auth.login(EMAIL, PASSWORD, ip="10.0.0.1")  # no longer refused
    actions = _actions(db)
    assert "signup.created" in actions and "signup.email_verified" in actions
    with SqliteState(db) as state:
        kinds = {r["kind"] for r in state.sql("SELECT kind FROM consents")}
    assert kinds == {"terms", "privacy", "risk"}


def test_a_wrong_password_is_still_invalid_credentials_before_the_gate(svc, auth):
    _sign_up(svc)
    with pytest.raises(InvalidCredentials):
        auth.login(EMAIL, "not the right password at all", ip="10.0.0.1")


def test_a_link_works_once(svc, mailer):
    _sign_up(svc)
    token = mailer.last("verify").token()
    svc.confirm_email(token)
    with pytest.raises(LinkRefused) as exc:
        svc.confirm_email(token)
    assert exc.value.code == "link_used"
    with pytest.raises(LinkRefused) as bad:
        svc.confirm_email("nope")
    assert bad.value.code == "link_invalid"


def test_an_expired_link_is_refused(svc, mailer, clock, cfg):
    _sign_up(svc)
    clock.advance(hours=cfg.verify_link_hours + 1)
    with pytest.raises(LinkRefused) as exc:
        svc.confirm_email(mailer.last("verify").token())
    assert exc.value.code == "link_invalid"


def test_resend_replaces_the_old_link(svc, mailer):
    _sign_up(svc)
    old = mailer.last("verify").token()
    svc.resend(EMAIL, ip="10.0.0.2")
    new = mailer.last("verify").token()
    assert new != old
    with pytest.raises(LinkRefused):
        svc.confirm_email(old)
    assert svc.confirm_email(new) == "verified"


# ---- no enumeration --------------------------------------------------------------


def test_a_known_address_gets_the_same_answer_and_an_already_registered_email(svc, db, mailer):
    add_user(db, EMAIL, Role.TRADER)
    assert _sign_up(svc) == "check_email"
    assert _users(db) == []
    assert mailer.last().email.purpose == "already_registered"


def test_an_unconfirmed_address_signing_up_again_gets_a_fresh_link(svc, db, mailer):
    _sign_up(svc)
    first = mailer.last("verify").token()
    assert _sign_up(svc, ip="10.0.0.9") == "check_email"
    assert len(_users(db)) == 1
    assert mailer.last("verify").token() != first


def test_forgot_password_answers_the_same_for_unknown_addresses(svc, mailer):
    svc.forgot_password("nobody@example.com", ip="10.0.0.1")
    assert mailer.sent == []


# ---- refusals ----------------------------------------------------------------------


def test_closed_mode_refuses(svc, cfg, db):
    cfg.mode = "closed"
    with pytest.raises(SignupClosed):
        _sign_up(svc)
    assert _users(db) == []


def test_the_honeypot_creates_nothing_and_answers_as_usual(svc, db, mailer):
    assert _sign_up(svc, honeypot="http://spam.example") == "check_email"
    assert _users(db) == [] and mailer.sent == []
    assert "signup.blocked" in _actions(db)


def _blocked_rows(db) -> list[dict]:
    with SqliteState(db) as state:
        rows = state.sql("SELECT * FROM audit_log WHERE action = 'signup.blocked' ORDER BY id")
        return [dict(r) for r in rows]


def test_the_same_refusal_is_on_record_once_an_hour(svc, cfg, db, clock):
    cfg.mode = "closed"

    def refused(ip: str) -> None:
        with pytest.raises(SignupClosed):
            _sign_up(svc, ip=ip)

    for _ in range(20):
        refused("203.0.113.7")
    assert len(_blocked_rows(db)) == 1
    refused("203.0.113.8")  # another address has its own row
    assert [r["ip"] for r in _blocked_rows(db)] == ["203.0.113.7", "203.0.113.8"]
    for i in range(1, 6):  # one IPv6 network is one client
        refused(f"2001:db8:0:0:{i}::1")
    assert len(_blocked_rows(db)) == 3
    clock.advance(minutes=61)
    refused("203.0.113.7")
    assert len(_blocked_rows(db)) == 4


def test_each_reason_of_a_refusal_has_its_own_row(svc, cfg, captcha, db):
    for _ in range(3):
        _sign_up(svc, honeypot="x", ip="203.0.113.7")
    captcha.answer = False
    for _ in range(3):
        with pytest.raises(CaptchaFailed):
            _sign_up(svc, ip="203.0.113.7")
    captcha.answer = True
    cfg.blocked_domains = ["example.org"]
    for _ in range(3):
        with pytest.raises(FieldError):
            _sign_up(svc, email="x@example.org", ip="203.0.113.7")
    cfg.per_ip_per_hour = 1
    for _ in range(3):
        with pytest.raises(RateLimitedError):
            _sign_up(svc, ip="203.0.113.7")
    reasons = [json.loads(r["details_json"])["reason"] for r in _blocked_rows(db)]
    assert reasons == ["honeypot", "captcha", "domain", "rate_limited"]


def test_the_record_of_refusals_has_an_hourly_limit_over_all_addresses(svc, cfg, db, clock):
    cfg.mode = "closed"
    for i in range(210):
        with pytest.raises(SignupClosed):
            _sign_up(svc, ip=f"203.0.{i // 200}.{i % 200}")
    assert len(_blocked_rows(db)) == 200
    clock.advance(minutes=61)
    with pytest.raises(SignupClosed):
        _sign_up(svc, ip="203.0.113.7")
    assert len(_blocked_rows(db)) == 201


def test_a_failed_captcha_is_refused(svc, captcha, db):
    captcha.answer = False
    with pytest.raises(CaptchaFailed):
        _sign_up(svc, captcha_token="bad")
    assert _users(db) == []


@pytest.mark.parametrize("field", ["accept_terms", "accept_risk"])
def test_consent_is_required(svc, field):
    with pytest.raises(FieldError) as exc:
        _sign_up(svc, **{field: False})
    assert (exc.value.field, exc.value.code) == (field, "consent_missing")


def test_disposable_and_blocked_domains_are_refused(svc, cfg):
    cfg.disposable_email = "block"  # off by default (Owner S7)
    with pytest.raises(FieldError) as exc:
        _sign_up(svc, email="x@mailinator.com")
    assert exc.value.code == "email_domain_blocked"
    cfg.blocked_domains = ["example.org"]
    with pytest.raises(FieldError):
        _sign_up(svc, email="x@sub.example.org")


def test_a_malformed_email_is_refused(svc):
    with pytest.raises(FieldError) as exc:
        _sign_up(svc, email="not an email")
    assert (exc.value.field, exc.value.code) == ("email", "email_invalid")


@pytest.mark.parametrize(
    ("password", "code"),
    [
        ("short", "password_too_short"),
        ("x" * 257, "password_too_long"),
        ("passwordpassword", "password_common"),
        ("AdaLovelace2026!", "password_common"),
    ],
)
def test_the_password_policy_applies(svc, password, code):
    with pytest.raises(FieldError) as exc:
        _sign_up(svc, password=password)
    assert (exc.value.field, exc.value.code) == ("password", code)


def test_the_ip_limit_answers_429(svc, cfg):
    cfg.per_ip_per_hour = 2
    _sign_up(svc, email="a1@example.com")
    _sign_up(svc, email="a2@example.com")
    with pytest.raises(RateLimitedError):
        _sign_up(svc, email="a3@example.com")
    _sign_up(svc, email="a4@example.com", ip="10.0.0.99")  # another address is fine


# ---- approval ----------------------------------------------------------------------


def test_approval_mode_waits_for_an_admin_after_the_email(svc, cfg, db, auth, mailer, published):
    cfg.mode = "approval"
    assert _sign_up(svc) == "check_email"
    assert svc.confirm_email(mailer.last("verify").token()) == "awaiting_approval"
    with pytest.raises(AccountNotReady) as exc:
        auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    assert exc.value.code == "awaiting_approval"
    assert any("signup:approval" in (e.dedupe_key or "") for e in published)

    admin_id = add_user(db, "admin@example.com", Role.ADMIN)
    admin = session_principal(admin_id, Role.ADMIN)
    assert svc.pending_count(admin) == 1
    (user,) = _users(db)
    svc.approve(admin, user["id"])
    assert mailer.last().email.purpose == "approved"
    auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    assert svc.pending_count(admin) == 0


def test_without_email_new_accounts_wait_for_an_admin(svc, db, mailer, auth):
    mailer.works = False
    assert _sign_up(svc) == "awaiting_approval"
    (user,) = _users(db)
    assert user["approval"] == "pending" and mailer.sent == []
    with pytest.raises(AccountNotReady) as exc:
        auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    assert exc.value.code == "awaiting_approval"


def test_past_the_daily_cap_new_accounts_wait(svc, cfg, db):
    cfg.max_new_accounts_per_day = 1
    assert _sign_up(svc, email="a1@example.com") == "check_email"
    # Same answer as below the cap (no enumeration), but the account waits.
    assert _sign_up(svc, email="a2@example.com", ip="10.0.0.2") == "check_email"
    held = next(u for u in _users(db) if u["email"] == "a2@example.com")
    assert held["approval"] == "pending"


def test_approve_refuses_an_account_that_is_not_waiting(svc, db):
    from stonks.app.errors import ConflictError

    _sign_up(svc)
    (user,) = _users(db)
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    with pytest.raises(ConflictError):
        svc.approve(admin, user["id"])


def test_a_viewer_cannot_list_or_approve(svc, db):
    from stonks.auth import PermissionDenied

    viewer = session_principal(add_user(db, "v@example.com", Role.VIEWER), Role.VIEWER)
    with pytest.raises(PermissionDenied):
        svc.list_signups(viewer)


# ---- password reset ----------------------------------------------------------------


def test_reset_password_by_link(svc, db, auth, mailer):
    add_user(db, EMAIL, Role.TRADER)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    sent = mailer.last("reset")
    with pytest.raises(FieldError):
        svc.reset_password(sent.token(), "short")
    svc.reset_password(sent.token(), "a brand new long passphrase")  # still usable
    with pytest.raises(InvalidCredentials):
        auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    auth.login(EMAIL, "a brand new long passphrase", ip="10.0.0.1")
    with pytest.raises(LinkRefused) as exc:
        svc.reset_password(sent.token(), "another long passphrase here")
    assert exc.value.code == "link_used"
    assert "auth.password.reset_done" in _actions(db)


def test_forgot_password_without_email_says_so(svc, mailer):
    mailer.works = False
    with pytest.raises(EmailUnavailable):
        svc.forgot_password(EMAIL)


# ---- delete and cleanup ------------------------------------------------------------


def test_unconfirmed_accounts_are_purged_after_the_window(svc, cfg, db, clock):
    _sign_up(svc)
    assert svc.purge_unverified() == {"purged": 0, "failed": 0}
    clock.advance(days=cfg.unverified_days + 1)
    assert svc.purge_unverified() == {"purged": 1, "failed": 0}
    assert _users(db) == []
    assert "signup.purged" in _actions(db)


def test_admin_delete_purges_a_waiting_account(svc, db):
    _sign_up(svc)
    (user,) = _users(db)
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    assert svc.delete_account(admin, user["id"], reason="asked by email") == "purged"
    assert _users(db) == []


def test_admin_delete_erases_an_account_that_signed_in(svc, db, auth, mailer):
    _sign_up(svc)
    svc.confirm_email(mailer.last("verify").token())
    auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    (user,) = _users(db)
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    # REQ-ACCT-ID-12: an admin deletes an account that was used only once it is disabled.
    with pytest.raises(ConflictError, match="disable"):
        svc.delete_account(admin, user["id"], reason="asked by email")
    auth.update_user(admin, user["id"], status="disabled")
    assert svc.delete_account(admin, user["id"], reason="asked by email") == "erased"
    (gone,) = _users(db)
    assert gone["deleted_at"] is not None and gone["email"] is None
    with pytest.raises(InvalidCredentials):
        auth.login(EMAIL, PASSWORD, ip="10.0.0.1")


def test_the_ip_window_slides(svc, cfg, clock):
    cfg.per_ip_per_hour = 1
    _sign_up(svc, email="a1@example.com")
    with pytest.raises(RateLimitedError) as exc:
        _sign_up(svc, email="a2@example.com")
    assert 0 < exc.value.retry_after <= 3601
    clock.advance(hours=1, seconds=1)
    assert _sign_up(svc, email="a2@example.com") == "check_email"


# ---- hardening (security review of feat/open-signup) -----------------------------


def test_a_reset_link_does_not_skip_approval(svc, cfg, auth, mailer):
    """H1: in approval mode a reset link proves the mailbox, but the account
    still waits for an admin."""
    cfg.mode = "approval"
    _sign_up(svc)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    svc.reset_password(mailer.last("reset").token(), "a brand new long passphrase")
    with pytest.raises(AccountNotReady) as exc:
        auth.login(EMAIL, "a brand new long passphrase", ip="10.0.0.1")
    assert exc.value.code == "awaiting_approval"


def test_at_the_cap_a_known_and_a_new_address_get_the_same_answer(svc, cfg, db):
    """H2: the daily cap never tells a known address from a new one."""
    cfg.max_new_accounts_per_day = 1
    _sign_up(svc, email="a1@example.com")
    add_user(db, "known@example.com", Role.TRADER)
    known = _sign_up(svc, email="known@example.com", ip="10.0.0.2")
    new = _sign_up(svc, email="new@example.com", ip="10.0.0.3")
    assert known == new


def test_past_the_cap_the_email_must_still_be_confirmed(svc, cfg, db, auth, mailer):
    """M4: an account held by the cap gets a link too, and needs both the
    confirmed email and an admin's approval."""
    cfg.max_new_accounts_per_day = 1
    _sign_up(svc, email="a1@example.com")
    _sign_up(svc, email=EMAIL, ip="10.0.0.2")
    link = mailer.last("verify")
    assert link.to == EMAIL
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    held = next(u for u in _users(db) if u["email"] == EMAIL)
    assert held["approval"] == "pending"
    svc.approve(admin, held["id"])
    with pytest.raises(AccountNotReady) as exc:
        auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    assert exc.value.code == "email_unverified"
    assert svc.confirm_email(link.token()) == "verified"
    auth.login(EMAIL, PASSWORD, ip="10.0.0.1")


def test_without_email_an_admin_approval_still_stands_in_for_the_email(svc, db, mailer, auth):
    mailer.works = False
    _sign_up(svc)
    (user,) = _users(db)
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    svc.approve(admin, user["id"])
    auth.login(EMAIL, PASSWORD, ip="10.0.0.1")


def test_a_second_sign_up_on_an_unconfirmed_address_replaces_the_password(svc, auth, mailer):
    """M3: nobody proved the mailbox yet, so the newest sign-up wins and the
    first one's password no longer opens the account."""
    squatter = "squatter long passphrase 1"
    _sign_up(svc, password=squatter, display_name="Squatter")
    _sign_up(svc, ip="10.0.0.9")
    svc.confirm_email(mailer.last("verify").token())
    with pytest.raises(InvalidCredentials):
        auth.login(EMAIL, squatter, ip="10.0.0.1")
    auth.login(EMAIL, PASSWORD, ip="10.0.0.1")


def test_parallel_sign_ups_never_pass_the_ip_limit(svc, cfg, db):
    """M2: the check and the record are one transaction."""
    import threading

    cfg.per_ip_per_hour = 3
    barrier = threading.Barrier(8)
    outcomes: list[str] = []

    def one(i: int) -> None:
        barrier.wait()
        try:
            svc.resend(f"p{i}@example.com", ip="10.0.0.50")
            outcomes.append("ok")
        except RateLimitedError:
            outcomes.append("limited")

    threads = [threading.Thread(target=one, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("ok") == 3


def test_ipv6_clients_in_one_slash_64_share_the_ip_limit(svc, cfg):
    """M1: an IPv6 client owns a /64, so the limit keys on the network."""
    cfg.per_ip_per_hour = 1
    _sign_up(svc, email="a1@example.com", ip="2001:db8:1:2::1")
    with pytest.raises(RateLimitedError):
        _sign_up(svc, email="a2@example.com", ip="2001:db8:1:2:ffff::9")
    _sign_up(svc, email="a3@example.com", ip="2001:db8:1:3::1")  # another /64


def test_too_many_emails_to_one_address_answer_as_usual(svc, cfg, mailer, db):
    """L4: the per-address limit never answers 429 (a stranger could block
    someone's reset); it just sends nothing."""
    cfg.emails_per_address_per_hour = 1
    add_user(db, EMAIL, Role.TRADER)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    svc.forgot_password(EMAIL, ip="10.0.0.2")  # no 429
    svc.resend(EMAIL, ip="10.0.0.3")  # no 429
    assert len([s for s in mailer.sent if s.email.purpose == "reset"]) == 1


def test_a_password_change_revokes_open_reset_links(svc, db, auth, mailer, clock):
    """L3: a leaked reset link dies with any other password change."""
    from tests.integration.auth.helpers import enrol

    add_user(db, EMAIL, Role.TRADER)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    link = mailer.last("reset").token()
    session, _, _ = enrol(auth, EMAIL, clock)
    principal = auth.principal_for_session(session.token, unsafe=False)
    auth.change_password(principal, PASSWORD, "a different long passphrase")
    with pytest.raises(LinkRefused):
        svc.reset_password(link, "an attacker long passphrase")


def test_an_api_token_obeys_the_sign_in_gate(svc, db, auth, mailer):
    """L5: an account sent back to waiting keeps no way in by API token."""
    from stonks.auth import NotAuthenticated

    _sign_up(svc)
    svc.confirm_email(mailer.last("verify").token())
    (user,) = _users(db)
    _, token = auth.create_token(
        session_principal(user["id"], Role.VIEWER), name="t", scopes=["read"]
    )
    assert auth.principal_for_bearer(token).user_id == user["id"]
    with SqliteState(db) as state:
        state.execute("UPDATE users SET approval = 'pending' WHERE id = ?", [user["id"]])
    with pytest.raises(NotAuthenticated):
        auth.principal_for_bearer(token)


def test_admins_get_one_high_alert_past_the_sign_up_threshold(svc, cfg, db, published):
    """REQ-ACCT-REG-14: a warning only, no account waits for it."""
    cfg.alert_per_day = 2
    for n in range(4):
        assert _sign_up(svc, email=f"s{n}@example.com", ip=f"10.0.0.{n + 1}") == "check_email"
    alerts = [e for e in published if "sign-ups in 24 hours" in e.title]
    assert len(alerts) == 1
    assert alerts[0].urgency == "high"
    assert all(u["approval"] is None for u in _users(db))


def test_no_alert_when_the_threshold_is_off(svc, cfg, published):
    cfg.alert_per_day = None
    for n in range(3):
        _sign_up(svc, email=f"s{n}@example.com", ip=f"10.0.0.{n + 1}")
    assert not [e for e in published if "sign-ups in 24 hours" in e.title]


def test_the_sign_ups_list_says_where_each_came_from(svc, db):
    _sign_up(svc, ip="100.64.1.2")
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    [row] = svc.list_signups(admin)
    assert row.signup_place == "Tailscale"
    assert row.signup_country is None


def test_the_sign_ups_list_names_the_country_from_a_geo_ip_file(svc, db, tmp_path, monkeypatch):
    """REQ-ACCT-REG-14: with ``[accounts] geoip_country_file`` set, each
    sign-up shows the country of its IP next to the words."""
    from stonks.auth.geoip import country_lookup

    ranges = tmp_path / "ranges.csv"
    ranges.write_text("5.54.0.0,5.55.255.255,GR\n", encoding="utf-8")
    monkeypatch.setattr(svc, "_country", lambda: country_lookup(ranges))
    _sign_up(svc, ip="5.55.1.2")
    _sign_up(svc, email="lan@example.com", ip="10.0.0.9")
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    rows = {r.user.email: r for r in svc.list_signups(admin)}
    assert rows[EMAIL].signup_place == "Internet"
    assert rows[EMAIL].signup_country == "GR"
    assert rows["lan@example.com"].signup_country is None


# ---- time zone (REQ-ACCT-ID-9) ---------------------------------------------------


def test_the_browsers_time_zone_is_kept_on_the_new_account(svc, db):
    _sign_up(svc, timezone="Europe/Athens")
    (user,) = _users(db)
    assert user["timezone"] == "Europe/Athens" and user["timezone_set_at"]


def test_an_unknown_time_zone_never_stops_a_sign_up(svc, db):
    assert _sign_up(svc, timezone="Mars/Olympus") == "check_email"
    (user,) = _users(db)
    assert user["timezone"] == "UTC" and user["timezone_set_at"] is None


def test_the_newest_sign_up_of_an_unconfirmed_address_sets_the_zone(svc, db):
    _sign_up(svc, timezone="Europe/Athens")
    _sign_up(svc, timezone="Asia/Tokyo", ip="10.0.0.2")
    (user,) = _users(db)
    assert user["timezone"] == "Asia/Tokyo"


# ---- any name and any address (REQ-QUAL-I18N-8) --------------------------------


@pytest.mark.parametrize(
    "name",
    ["Σάββας Παπαδόπουλος", "李小龍", "Zoë Ångström-Øster", "محمد علي", "Nguyễn Thị Minh"],
)
def test_any_unicode_name_signs_up(svc, db, name):
    assert _sign_up(svc, display_name=name) == "check_email"
    (user,) = _users(db)
    assert user["display_name"] == name


def test_a_name_is_stored_in_one_unicode_form(svc, db):
    decomposed = "Zoe\u0308 Ange\u0301lique"
    _sign_up(svc, display_name=decomposed)
    (user,) = _users(db)
    assert user["display_name"] == "Zoë Angélique"


@pytest.mark.parametrize("name", ["Ada\u202eecalevol", "Ada\x00", "Ada\u200b"])
def test_a_name_with_hidden_control_characters_is_refused(svc, name):
    with pytest.raises(FieldError) as exc:
        _sign_up(svc, display_name=name)
    assert exc.value.field == "display_name"


@pytest.mark.parametrize("address", ["χρήστης@παράδειγμα.ελ", "anna@bücher.de", "Zoë@example.com"])
def test_an_internationalised_address_signs_up_confirms_and_signs_in(
    svc, db, auth, mailer, address
):
    assert _sign_up(svc, email=address) == "check_email"
    (user,) = _users(db)
    assert user["email"] == address.lower()
    sent = mailer.last("verify")
    assert sent.to == address.lower()
    assert svc.confirm_email(sent.token()) == "verified"
    auth.login(address, PASSWORD, ip="10.0.0.1")


def test_the_address_matches_however_its_accents_were_typed(svc, auth, mailer):
    _sign_up(svc, email="zoë@example.com")
    svc.confirm_email(mailer.last("verify").token())
    auth.login("zoe\u0308@example.com", PASSWORD, ip="10.0.0.1")
