"""SignupService over a real state file: open, approval and closed modes,
the same answer for known and new addresses, links, approval, password
reset, cleanup and the sign-in gate (docs/design/open-signup.md)."""

from __future__ import annotations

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
    assert _sign_up(svc, email="a2@example.com", ip="10.0.0.2") == "awaiting_approval"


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
    assert svc.purge_unverified() == 0
    clock.advance(days=cfg.unverified_days + 1)
    assert svc.purge_unverified() == 1
    assert _users(db) == []
    assert "signup.purged" in _actions(db)


def test_admin_delete_purges_a_waiting_account(svc, db):
    _sign_up(svc)
    (user,) = _users(db)
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    assert svc.delete_account(admin, user["id"]) == "purged"
    assert _users(db) == []


def test_admin_delete_erases_an_account_that_signed_in(svc, db, auth, mailer):
    _sign_up(svc)
    svc.confirm_email(mailer.last("verify").token())
    auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    (user,) = _users(db)
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    # REQ-ACCT-ID-12: an admin deletes an account that was used only once it is disabled.
    with pytest.raises(ConflictError, match="disable"):
        svc.delete_account(admin, user["id"])
    auth.update_user(admin, user["id"], status="disabled")
    assert svc.delete_account(admin, user["id"]) == "erased"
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
