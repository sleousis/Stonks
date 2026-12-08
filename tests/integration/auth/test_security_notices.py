"""AuthService tells the person about new sign-ins and credential changes
(REQ-ACCT-AUTH-15) and lists and ends their sessions (REQ-UX-SEC-3)."""

from __future__ import annotations

from contextlib import contextmanager

import pyotp
import pytest

from stonks.accounts import Role
from stonks.app.errors import NotFoundError
from stonks.auth import AuthService, AuthSettings, InvalidCredentials
from stonks.auth.notices import SecurityNotice, configured_notifier
from stonks.auth.service import session_public_id
from stonks.notify.settings import NotifySettings
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import (
    FAST_HASHER,
    PASSWORD,
    Clock,
    add_user,
    session_principal,
)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
PHONE = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"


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
def sent():
    return []


@pytest.fixture
def svc(db, clock, sent):
    @contextmanager
    def factory():
        with SqliteState(db) as state:
            yield state

    return AuthService(
        factory,
        settings=AuthSettings(),
        hasher=FAST_HASHER,
        box=SecretBox(KeyRing.parse(f"k1:{generate_key()}")),
        clock=clock,
        notifier=lambda state, notice: sent.append(notice),
    )


def _first_sign_in(svc, email, clock, *, ip="10.0.0.1", ua=UA):
    login = svc.login(email, PASSWORD, ip=ip, user_agent=ua)
    info = svc.session(login.session.token, unsafe=False)
    start = svc.enrol_start(info)
    done = svc.enrol_confirm(info, pyotp.TOTP(start.secret).at(clock()), ip=ip, user_agent=ua)
    return done.session, start.secret


def _sign_in(svc, email, secret, clock, *, ip="10.0.0.1", ua=UA):
    clock.advance(seconds=31)
    login = svc.login(email, PASSWORD, ip=ip, user_agent=ua)
    info = svc.session(login.session.token, unsafe=False)
    done = svc.verify_mfa(info, code=pyotp.TOTP(secret).at(clock()), ip=ip, user_agent=ua)
    return done.session


def _kinds(sent):
    return [n.kind for n in sent if n.worth_sending]


def test_enrolment_is_a_credential_change(svc, db, clock, sent):
    uid = add_user(db, "alice@example.com")
    _first_sign_in(svc, "alice@example.com", clock)
    assert [(n.user_id, n.kind) for n in sent] == [(uid, "mfa_enrolled")]


def test_same_device_is_quiet_and_a_new_device_is_told(svc, db, clock, sent):
    add_user(db, "alice@example.com")
    _, secret = _first_sign_in(svc, "alice@example.com", clock)
    sent.clear()
    _sign_in(svc, "alice@example.com", secret, clock)
    assert _kinds(sent) == []
    _sign_in(svc, "alice@example.com", secret, clock, ua=PHONE)
    [notice] = [n for n in sent if n.worth_sending]
    assert notice.kind == "sign_in" and notice.new_device and notice.failures == 0
    # The phone is known now.
    sent.clear()
    _sign_in(svc, "alice@example.com", secret, clock, ua=PHONE)
    assert _kinds(sent) == []


def test_a_device_unseen_for_90_days_is_new_again(svc, db, clock, sent):
    add_user(db, "alice@example.com")
    _, secret = _first_sign_in(svc, "alice@example.com", clock)
    clock.advance(days=91)
    sent.clear()
    _sign_in(svc, "alice@example.com", secret, clock)
    assert [n.new_device for n in sent if n.worth_sending] == [True]


def test_sign_in_after_failed_tries_is_told_with_the_count(svc, db, clock, sent):
    add_user(db, "alice@example.com")
    _, secret = _first_sign_in(svc, "alice@example.com", clock)
    for _ in range(2):
        with pytest.raises(InvalidCredentials):
            svc.login("alice@example.com", "wrong password", ip="10.0.0.1")
    sent.clear()
    _sign_in(svc, "alice@example.com", secret, clock)
    [notice] = [n for n in sent if n.worth_sending]
    assert notice.failures == 2 and not notice.new_device
    # The count starts again after a sign-in.
    sent.clear()
    _sign_in(svc, "alice@example.com", secret, clock)
    assert _kinds(sent) == []


def test_credential_changes_are_told(svc, db, clock, sent):
    uid = add_user(db, "alice@example.com")
    admin = add_user(db, "root@example.com", role=Role.ADMIN)
    _first_sign_in(svc, "alice@example.com", clock)
    me = session_principal(uid, Role.TRADER)
    sent.clear()
    svc.change_password(me, PASSWORD, "a much newer passphrase here")
    info, _ = svc.create_token(me, name="backup", scopes=["read"])
    svc.revoke_token(me, info.id)
    svc.regenerate_recovery_codes(me)
    boss = session_principal(admin, Role.ADMIN)
    svc.reset_password(boss, uid, "an admin chosen passphrase")
    svc.reset_mfa(boss, uid)
    assert [(n.user_id, n.kind) for n in sent] == [
        (uid, "password_changed"),
        (uid, "token_created"),
        (uid, "token_revoked"),
        (uid, "recovery_codes"),
        (uid, "password_reset"),
        (uid, "mfa_reset"),
    ]
    assert sent[1].token_name == "backup"


def test_a_failing_notifier_never_blocks_the_change(db, clock):
    @contextmanager
    def factory():
        with SqliteState(db) as state:
            yield state

    def broken(state, notice):
        raise RuntimeError("push is down")

    svc = AuthService(
        factory,
        settings=AuthSettings(),
        hasher=FAST_HASHER,
        box=SecretBox(KeyRing.parse(f"k1:{generate_key()}")),
        clock=clock,
        notifier=broken,
    )
    add_user(db, "alice@example.com")
    session, _ = _first_sign_in(svc, "alice@example.com", clock)
    assert svc.principal_for_session(session.token, unsafe=False)


def test_notices_reach_the_feed_through_the_router(db, clock):
    @contextmanager
    def factory():
        with SqliteState(db) as state:
            yield state

    svc = AuthService(
        factory,
        settings=AuthSettings(),
        hasher=FAST_HASHER,
        box=SecretBox(KeyRing.parse(f"k1:{generate_key()}")),
        clock=clock,
        notifier=configured_notifier(NotifySettings()),
    )
    uid = add_user(db, "alice@example.com")
    _first_sign_in(svc, "alice@example.com", clock)
    with SqliteState(db) as state:
        rows = state.sql("SELECT title, category, user_id FROM alerts WHERE user_id = ?", [uid])
        outbox = state.sql("SELECT urgency, deep_link FROM notification_outbox")
    assert [(r["title"], r["category"]) for r in rows] == [
        ("Two-step sign-in was set up", "system")
    ]
    assert outbox[0]["urgency"] == "high" and outbox[0]["deep_link"] == "/profile#sessions"


# ---- the session list ---------------------------------------------------------------


def test_list_sessions_marks_the_current_one(svc, db, clock):
    uid = add_user(db, "alice@example.com")
    first, secret = _first_sign_in(svc, "alice@example.com", clock)
    _sign_in(svc, "alice@example.com", secret, clock, ip="100.70.1.2", ua=PHONE)
    principal = svc.principal_for_session(first.token, unsafe=False)
    sessions = svc.list_sessions(principal)
    assert len(sessions) == 2  # pending sessions never show
    current = [s for s in sessions if s.current]
    assert len(current) == 1 and current[0].device == "Firefox on Windows"
    other = next(s for s in sessions if not s.current)
    assert other.device == "Chrome on Android" and other.place == "Tailscale"
    assert other.ip == "100.70.1.2"
    assert all(s.id != principal.credential_id for s in sessions)
    assert uid


def test_sign_out_everywhere_else_keeps_this_session(svc, db, clock, sent):
    add_user(db, "alice@example.com")
    first, secret = _first_sign_in(svc, "alice@example.com", clock)
    second = _sign_in(svc, "alice@example.com", secret, clock, ua=PHONE)
    principal = svc.principal_for_session(first.token, unsafe=False)
    sent.clear()
    assert svc.revoke_other_sessions(principal) == 1
    assert [s.current for s in svc.list_sessions(principal)] == [True]
    with pytest.raises(Exception):  # noqa: B017 - NotAuthenticated
        svc.principal_for_session(second.token, unsafe=False)
    assert _kinds(sent) == ["sessions_revoked"]
    assert svc.revoke_other_sessions(principal) == 0


def test_sign_out_one_session_and_not_someone_elses(svc, db, clock):
    add_user(db, "alice@example.com")
    add_user(db, "bob@example.com")
    first, secret = _first_sign_in(svc, "alice@example.com", clock)
    _sign_in(svc, "alice@example.com", secret, clock, ua=PHONE)
    bob_session, _ = _first_sign_in(svc, "bob@example.com", clock)
    alice = svc.principal_for_session(first.token, unsafe=False)
    bob = svc.principal_for_session(bob_session.token, unsafe=False)
    phone = next(s for s in svc.list_sessions(alice) if not s.current)
    with pytest.raises(NotFoundError):
        svc.revoke_session(bob, phone.id)
    svc.revoke_session(alice, phone.id)
    assert [s.current for s in svc.list_sessions(alice)] == [True]
    assert session_public_id("x") != session_public_id("y")


def test_session_actions_are_audited(svc, db, clock):
    add_user(db, "alice@example.com")
    first, secret = _first_sign_in(svc, "alice@example.com", clock)
    _sign_in(svc, "alice@example.com", secret, clock, ua=PHONE)
    principal = svc.principal_for_session(first.token, unsafe=False)
    svc.revoke_other_sessions(principal, ip="10.0.0.1")
    with SqliteState(db) as state:
        rows = state.sql(
            "SELECT details_json FROM audit_log WHERE action = ?", ["auth.session.revoke_others"]
        )
    assert len(rows) == 1 and '"count": 1' in rows[0]["details_json"]


def test_notice_dataclass_defaults():
    n = SecurityNotice("u", "sign_in")
    assert n.failures == 0 and not n.new_device
