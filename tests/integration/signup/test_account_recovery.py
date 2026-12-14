"""Verification limits, a reset that keeps the second factor, a lost second
factor reset for strangers, security mails and a confirmed alert address
(REQ-ACCT-REG-2, -8, -15, -18, REQ-QUAL-OPEN-13, -14, REQ-NOTIF-MAIL-8)."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import timedelta

import pyotp
import pytest

from stonks.accounts import Role
from stonks.accounts.deletion import AccountDeletion
from stonks.app.errors import ConflictError, RateLimitedError
from stonks.auth import AuthService, AuthSettings, InvalidCredentials, NotAuthenticated, Principal
from stonks.auth.errors import PermissionDenied, SecondFactorNeeded
from stonks.auth.mfa_recovery import RecoveryRequests
from stonks.auth.notices import router_notifier, security_mail
from stonks.auth.principal import ROLE_SCOPES
from stonks.notify.alert_email import AlertEmailAddresses
from stonks.notify.prefs import PreferenceStore
from stonks.notify.smtp import EmailChannel, SmtpSettings
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.signup.errors import LinkRefused
from stonks.signup.service import SignupService
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState
from tests.fakes.signup import FakeCaptcha, FakeMailer
from tests.integration.auth.helpers import (
    FAST_HASHER,
    PASSWORD,
    Clock,
    add_user,
    enrol,
    session_principal,
)

EMAIL = "ada@example.com"
NEW_PASSWORD = "a brand new long passphrase"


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
def published():
    return []


def _factory(db):
    @contextmanager
    def factory():
        with SqliteState(db) as state:
            yield state

    return factory


@pytest.fixture
def auth(db, clock, mailer, published):
    """Auth with the security notices wired as the app wires them."""
    return AuthService(
        _factory(db),
        settings=AuthSettings(),
        hasher=FAST_HASHER,
        box=SecretBox(KeyRing.parse(f"k1:{generate_key()}")),
        clock=clock,
        notifier=router_notifier(lambda state, e: published.append(e), security_mail(mailer)),
    )


@pytest.fixture
def svc(db, clock, cfg, mailer, auth, published):
    return SignupService(
        _factory(db),
        auth=auth,
        settings=lambda: cfg,
        mailer=mailer,
        captcha=lambda s: FakeCaptcha(),
        publish=lambda state, event: published.append(event),
        clock=clock,
        data_dir=lambda: db.parent,
    )


def _sign_up(svc, email=EMAIL):
    return svc.sign_up(
        email=email,
        display_name="Ada Lovelace",
        password=PASSWORD,
        accept_terms=True,
        accept_risk=True,
        ip="10.0.0.1",
    )


def _self_user(svc, mailer, auth, clock):
    """A confirmed self-registered account with an authenticator."""
    _sign_up(svc)
    svc.confirm_email(mailer.last("verify").token())
    session, secret, codes = enrol(auth, EMAIL, clock)
    return session, secret, codes


def _uid(db, email=EMAIL):
    with SqliteState(db) as state:
        return state.sql("SELECT id FROM users WHERE email = ?", [email])[0]["id"]


def _actions(db):
    with SqliteState(db) as state:
        return [r["action"] for r in state.sql("SELECT action FROM audit_log ORDER BY id")]


# ---- REQ-ACCT-REG-2: verification ------------------------------------------------------


def test_resend_sends_at_most_five_links_an_hour(svc, mailer, clock, cfg):
    assert cfg.resend_per_hour == 5
    _sign_up(svc)  # the first link
    for _ in range(4):
        svc.resend(EMAIL, ip="10.0.0.2")
    assert len([m for m in mailer.sent if m.email.purpose == "verify"]) == 5
    svc.resend(EMAIL, ip="10.0.0.2")  # the usual answer, nothing sent
    assert len([m for m in mailer.sent if m.email.purpose == "verify"]) == 5
    clock.advance(hours=1, seconds=1)
    svc.resend(EMAIL, ip="10.0.0.2")
    assert len([m for m in mailer.sent if m.email.purpose == "verify"]) == 6


def test_a_link_opened_on_another_device_lets_the_first_one_sign_in(svc, mailer, auth):
    _sign_up(svc)
    # The link opens on a phone: no session, no cookie of the first device.
    assert svc.confirm_email(mailer.last("verify").token(), ip="10.9.9.9") == "verified"
    # The first device signs in next, with nothing carried over.
    login = auth.login(EMAIL, PASSWORD, ip="10.0.0.1")
    assert login.next_step == "enrol"


# ---- REQ-QUAL-OPEN-13 and REQ-ACCT-REG-8: the reset link --------------------------------


def test_a_reset_link_expires_after_thirty_minutes(svc, db, mailer, clock, cfg):
    assert cfg.reset_link_minutes == 30
    add_user(db, EMAIL, Role.TRADER)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    token = mailer.last("reset").token()
    clock.advance(minutes=30, seconds=1)
    with pytest.raises(LinkRefused) as exc:
        svc.reset_password(token, NEW_PASSWORD)
    assert exc.value.code == "link_invalid"


def test_a_reset_link_still_works_just_before_thirty_minutes(svc, db, mailer, clock):
    add_user(db, EMAIL, Role.TRADER)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    clock.advance(minutes=29)
    svc.reset_password(mailer.last("reset").token(), NEW_PASSWORD)


def test_a_reset_ends_every_existing_session(svc, db, auth, mailer, clock):
    add_user(db, EMAIL, Role.TRADER)
    session, secret, _ = enrol(auth, EMAIL, clock)
    assert auth.session(session.token, unsafe=False) is not None
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    clock.advance(seconds=31)
    code = pyotp.TOTP(secret).at(clock())
    svc.reset_password(mailer.last("reset").token(), NEW_PASSWORD, code=code)
    with pytest.raises(NotAuthenticated):
        auth.session(session.token, unsafe=False)


# ---- REQ-ACCT-REG-8 and REQ-QUAL-OPEN-14: the second factor stays -----------------------


def test_a_reset_needs_the_second_factor_when_one_is_set_up(svc, db, auth, mailer, clock):
    add_user(db, EMAIL, Role.TRADER)
    _, secret, _ = enrol(auth, EMAIL, clock)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    token = mailer.last("reset").token()
    with pytest.raises(SecondFactorNeeded):
        svc.reset_password(token, NEW_PASSWORD)
    with pytest.raises(InvalidCredentials):
        svc.reset_password(token, NEW_PASSWORD, code="000000")
    clock.advance(seconds=31)
    # Neither refusal used up the link.
    svc.reset_password(token, NEW_PASSWORD, code=pyotp.TOTP(secret).at(clock()))
    with pytest.raises(InvalidCredentials):
        auth.login(EMAIL, PASSWORD, ip="10.0.0.1")


def test_a_recovery_code_also_passes_the_reset(svc, db, auth, mailer, clock):
    add_user(db, EMAIL, Role.TRADER)
    _, _, codes = enrol(auth, EMAIL, clock)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    svc.reset_password(mailer.last("reset").token(), NEW_PASSWORD, recovery_code=codes[0])
    assert "auth.password.reset_done" in _actions(db)


def test_after_a_reset_sign_in_still_asks_for_the_second_factor(svc, db, auth, mailer, clock):
    add_user(db, EMAIL, Role.TRADER)
    _, secret, _ = enrol(auth, EMAIL, clock)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    clock.advance(seconds=31)
    svc.reset_password(
        mailer.last("reset").token(), NEW_PASSWORD, code=pyotp.TOTP(secret).at(clock())
    )
    login = auth.login(EMAIL, NEW_PASSWORD, ip="10.0.0.1")
    assert login.next_step == "verify"
    info = auth.session(login.session.token, unsafe=False)
    assert info.pending  # no full session until a code or recovery code
    with pytest.raises(InvalidCredentials):
        auth.verify_mfa(info, code="000000", ip="10.0.0.1")
    clock.advance(seconds=31)
    done = auth.verify_mfa(info, code=pyotp.TOTP(secret).at(clock()), ip="10.0.0.1")
    assert done.session is not None


def test_a_reset_without_a_second_factor_needs_no_code(svc, db, auth, mailer):
    add_user(db, EMAIL, Role.TRADER)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    svc.reset_password(mailer.last("reset").token(), NEW_PASSWORD)
    assert auth.login(EMAIL, NEW_PASSWORD, ip="10.0.0.1").next_step == "enrol"


# ---- REQ-ACCT-REG-15: a stranger who lost both factors ---------------------------------


def _pending(auth):
    login = auth.login(EMAIL, PASSWORD, ip="10.0.0.5")
    assert login.next_step == "verify"
    return auth.session(login.session.token, unsafe=False)


def test_lost_factor_reset_waits_and_tells_every_channel(svc, db, auth, mailer, clock, published):
    _self_user(svc, mailer, auth, clock)
    svc.request_mfa_recovery(_pending(auth), ip="10.0.0.5")
    sent = mailer.last("recovery")
    assert sent.to == EMAIL
    published.clear()
    due = svc.confirm_mfa_recovery(sent.token(), ip="10.0.0.6")
    assert due.startswith("2026-09-29T12:")  # 72 h after the clock's start
    # Every channel: a security email and a high-urgency event to the person.
    assert mailer.last("security").to == EMAIL
    (event,) = [e for e in published if e.audience.user_ids == (_uid(db),)]
    assert event.urgency == "high" and "email" in event.skip_channels
    # Before the wait is over the code is still asked.
    clock.advance(hours=71)
    assert auth.login(EMAIL, PASSWORD, ip="10.0.0.5").next_step == "verify"
    clock.advance(hours=1, seconds=1)
    assert auth.login(EMAIL, PASSWORD, ip="10.0.0.5").next_step == "enrol"
    assert "auth.mfa.recovered" in _actions(db)
    # A reset second factor is a mailed security notice too.
    assert "two-step" in mailer.last("security").email.subject


def test_a_person_who_lost_the_password_too_recovers_from_the_reset_link(svc, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    svc.forgot_password(EMAIL, ip="10.0.0.5")
    link = mailer.last("reset").token()
    svc.request_mfa_recovery_by_link(link, ip="10.0.0.5")
    svc.confirm_mfa_recovery(mailer.last("recovery").token())
    # The link alone still opens nothing while the reset waits.
    with pytest.raises(SecondFactorNeeded):
        svc.reset_password(link, NEW_PASSWORD)
    clock.advance(hours=72, seconds=1)
    svc.forgot_password(EMAIL, ip="10.0.0.5")
    svc.reset_password(mailer.last("reset").token(), NEW_PASSWORD)
    assert auth.login(EMAIL, NEW_PASSWORD, ip="10.0.0.5").next_step == "enrol"


def test_a_bad_reset_link_cannot_ask_for_the_recovery(svc, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    with pytest.raises(LinkRefused):
        svc.request_mfa_recovery_by_link("nonsense")
    svc.forgot_password(EMAIL, ip="10.0.0.5")
    clock.advance(minutes=31)
    with pytest.raises(LinkRefused):
        svc.request_mfa_recovery_by_link(mailer.last("reset").token())
    assert not [m for m in mailer.sent if m.email.purpose == "recovery"]


def test_recovery_links_are_capped_an_hour(svc, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    info = _pending(auth)
    for _ in range(7):
        svc.request_mfa_recovery(info)
    assert len([m for m in mailer.sent if m.email.purpose == "recovery"]) == 5


def test_an_admin_reset_ends_a_waiting_request(svc, db, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    svc.request_mfa_recovery(_pending(auth))
    svc.confirm_mfa_recovery(mailer.last("recovery").token())
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    auth.reset_mfa(admin, _uid(db))
    assert svc.mfa_recovery_due(session_principal(_uid(db), Role.TRADER)) is None


def test_a_signed_in_session_cancels_the_reset(svc, db, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    svc.request_mfa_recovery(_pending(auth))
    svc.confirm_mfa_recovery(mailer.last("recovery").token())
    owner = session_principal(_uid(db), Role.TRADER)
    assert svc.mfa_recovery_due(owner) is not None
    assert svc.cancel_mfa_recovery(owner) is True
    assert svc.mfa_recovery_due(owner) is None
    clock.advance(hours=73)
    assert auth.login(EMAIL, PASSWORD, ip="10.0.0.5").next_step == "verify"


def test_an_api_token_cannot_cancel_the_reset(svc, db, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    svc.request_mfa_recovery(_pending(auth))
    svc.confirm_mfa_recovery(mailer.last("recovery").token())
    token = Principal.create(
        user_id=_uid(db),
        kind="human",
        role=Role.TRADER,
        scopes=ROLE_SCOPES[Role.TRADER],
        mfa_fresh=False,
        via="token",
    )
    with pytest.raises(PermissionDenied):
        svc.cancel_mfa_recovery(token)
    assert svc.mfa_recovery_due(session_principal(_uid(db), Role.TRADER)) is not None


def test_a_second_confirmation_never_moves_the_date(svc, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    svc.request_mfa_recovery(_pending(auth))
    first = svc.confirm_mfa_recovery(mailer.last("recovery").token())
    clock.advance(hours=10)
    svc.request_mfa_recovery(_pending(auth))
    assert svc.confirm_mfa_recovery(mailer.last("recovery").token()) == first


def test_an_admin_made_account_asks_its_admin(svc, db, auth, clock):
    add_user(db, EMAIL, Role.TRADER)
    enrol(auth, EMAIL, clock)
    with pytest.raises(ConflictError, match="admin"):
        svc.request_mfa_recovery(_pending(auth))


def test_a_signed_in_session_cannot_ask_for_the_reset(svc, auth, mailer, clock):
    session, _, _ = _self_user(svc, mailer, auth, clock)
    with pytest.raises(ConflictError):
        svc.request_mfa_recovery(auth.session(session.token, unsafe=False))


def test_the_recovery_link_works_once(svc, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    svc.request_mfa_recovery(_pending(auth))
    token = mailer.last("recovery").token()
    svc.confirm_mfa_recovery(token)
    with pytest.raises(LinkRefused) as exc:
        svc.confirm_mfa_recovery(token)
    assert exc.value.code == "link_used"


# ---- REQ-ACCT-REG-18: security mails ignore alert settings --------------------------------


def test_a_new_device_sign_in_is_mailed_even_with_email_alerts_off(
    svc, db, auth, mailer, clock, published
):
    _, secret, _ = _self_user(svc, mailer, auth, clock)
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO notification_prefs (user_id, category, channel, enabled, updated_at)"
            " VALUES (?, 'system', 'email', 0, '2026-09-26T12:00:00+00:00')",
            [_uid(db)],
        )
    mailer.sent.clear()
    login = auth.login(EMAIL, PASSWORD, ip="192.0.2.44", user_agent="Firefox/130 (Windows)")
    clock.advance(seconds=31)
    auth.verify_mfa(
        auth.session(login.session.token, unsafe=False),
        code=pyotp.TOTP(secret).at(clock()),
        ip="192.0.2.44",
        user_agent="Firefox/130 (Windows)",
    )
    mail = mailer.last("security")
    assert mail.to == EMAIL and "New sign-in" in mail.email.subject
    assert published[-1].skip_channels == ("email",)


def test_a_password_reset_is_mailed(svc, db, mailer):
    add_user(db, EMAIL, Role.TRADER)
    svc.forgot_password(EMAIL, ip="10.0.0.1")
    svc.reset_password(mailer.last("reset").token(), NEW_PASSWORD)
    assert mailer.last("security").email.subject == "Stonks: Your password was reset"


def test_deleting_an_account_mails_the_address_it_had(svc, db, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    uid = _uid(db)
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    auth.update_user(admin, uid, status="disabled")
    assert svc.delete_account(admin, uid, reason="asked") == "erased"
    gone = mailer.last("security")
    assert gone.to == EMAIL and gone.user_id is None
    assert gone.email.subject == "Your Stonks account was deleted"


def test_asking_to_delete_the_account_is_mailed_and_so_is_the_deletion(
    svc, db, auth, mailer, clock
):
    _self_user(svc, mailer, auth, clock)
    uid = _uid(db)
    with SqliteState(db) as state:
        deletion = AccountDeletion(state, clock=clock, mailer=mailer)
        deletion.request(uid, actor=f"user:{uid}")
        told = mailer.last("security")
        assert told.to == EMAIL
        assert told.email.subject == "Stonks: Your account will be deleted"
        clock.advance(days=8)
        assert deletion.run_due()["erased"] == 1
    assert mailer.last("security").email.subject == "Your Stonks account was deleted"


def test_a_new_sign_in_email_ends_a_waiting_reset(svc, db, auth, mailer, clock):
    _self_user(svc, mailer, auth, clock)
    uid = _uid(db)
    with SqliteState(db) as state, state.transaction():
        RecoveryRequests(state).start(uid, now=clock(), due=clock() + timedelta(hours=72))
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    auth.change_email(admin, uid, "new@example.com")
    with SqliteState(db) as state:
        assert RecoveryRequests(state).open(uid) is None


# ---- REQ-NOTIF-MAIL-8: an alert address needs its link ------------------------------------


def _alerts(db, mailer, clock):
    state = SqliteState(db)
    return state, AlertEmailAddresses(state, mailer, clock=clock)


def test_another_alert_address_gets_nothing_until_confirmed(db, mailer, clock):
    uid = add_user(db, EMAIL, Role.TRADER)
    state, alerts = _alerts(db, mailer, clock)
    with state:
        status = alerts.request(uid, "Friend@Example.org", actor=f"user:{uid}")
        assert status.pending == "friend@example.org" and status.in_use == EMAIL
        sent = mailer.last("alert_email")
        assert sent.to == "friend@example.org"
        # The email channel still sends to the account address.
        assert PreferenceStore(state).alert_address(uid) == EMAIL
        alerts.confirm(sent.token())
        assert PreferenceStore(state).alert_address(uid) == "friend@example.org"
        assert alerts.status(uid).custom
        with pytest.raises(LinkRefused):
            alerts.confirm(sent.token())


def test_the_account_address_needs_no_link_and_clears_the_other(db, mailer, clock):
    uid = add_user(db, EMAIL, Role.TRADER)
    state, alerts = _alerts(db, mailer, clock)
    with state:
        alerts.request(uid, "friend@example.org", actor=f"user:{uid}")
        old = mailer.last("alert_email").token()
        mailer.sent.clear()
        status = alerts.request(uid, EMAIL, actor=f"user:{uid}")
        assert status.pending is None and status.in_use == EMAIL
        assert mailer.sent == []
        with pytest.raises(LinkRefused):  # the open link died with it
            alerts.confirm(old)


def test_an_invalid_alert_address_is_refused(db, mailer, clock):
    from stonks.app.errors import FieldError

    uid = add_user(db, EMAIL, Role.TRADER)
    state, alerts = _alerts(db, mailer, clock)
    with state, pytest.raises(FieldError):
        alerts.request(uid, "not an address", actor=f"user:{uid}")


def test_confirmation_links_to_other_addresses_are_capped(db, mailer, clock):
    uid = add_user(db, EMAIL, Role.TRADER)
    state, alerts = _alerts(db, mailer, clock)
    with state:
        for n in range(5):
            alerts.request(uid, f"friend{n}@example.org", actor=f"user:{uid}")
        with pytest.raises(RateLimitedError):
            alerts.request(uid, "friend9@example.org", actor=f"user:{uid}")
        assert len(mailer.sent) == 5
        clock.advance(hours=1, seconds=1)
        alerts.request(uid, "friend9@example.org", actor=f"user:{uid}")


def test_the_email_channel_sends_only_to_a_confirmed_address(db, mailer, clock):
    uid = add_user(db, EMAIL, Role.TRADER)
    channel = EmailChannel(SmtpSettings(host="smtp.test", STONKS_SMTP_FROM="stonks@example.com"))
    state, alerts = _alerts(db, mailer, clock)
    with state:
        alerts.request(uid, "friend@example.org", actor=f"user:{uid}")
        assert channel.resolve(state, uid, "") == EMAIL
        alerts.confirm(mailer.last("alert_email").token())
        assert channel.resolve(state, uid, "") == "friend@example.org"


def test_account_mail_has_no_marketing_purpose(db):
    with SqliteState(db) as state, pytest.raises(sqlite3.IntegrityError):
        state.execute(
            "INSERT INTO account_emails (purpose, subject, next_attempt_at, created_at)"
            " VALUES ('marketing', 'x', '2026-01-01', '2026-01-01')"
        )
