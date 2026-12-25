"""A first password set by an admin is changed at the first sign-in
(REQ-ACCT-AUTH-12), a password change can also end API tokens and Telegram
(REQ-ACCT-AUTH-11), ending sessions needs a fresh second factor
(REQ-ACCT-SESS-8) and the shell signs out one person or everyone
(REQ-ACCT-SESS-9)."""

from __future__ import annotations

import pytest

from stonks.accounts import DEFAULT_OWNER_ID, Role
from stonks.app.errors import FieldError, ValidationError
from stonks.auth.errors import NotAuthenticated, PermissionDenied, StepUpRequired
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import (
    PASSWORD,
    Clock,
    add_user,
    enrol,
    make_service,
    session_principal,
)

NEW = "a password only I know 42"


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
def svc(db, clock):
    return make_service(db, clock=clock)


ADMIN = session_principal(DEFAULT_OWNER_ID, Role.ADMIN)


def _sql(db, sql, args=()):
    with SqliteState(db) as state:
        return [dict(r) for r in state.sql(sql, list(args))]


def _due(db, user_id) -> int:
    return _sql(db, "SELECT must_change_password AS m FROM users WHERE id = ?", [user_id])[0]["m"]


def _added(svc, email="bob@example.com"):
    return svc.create_user(
        ADMIN, email=email, display_name="Bob", role=Role.TRADER, password=PASSWORD
    ).user.id


# ---- first password ------------------------------------------------------------


def test_the_first_password_is_due_until_the_person_changes_it(svc, db, clock):
    uid = _added(svc)
    session, _, _ = enrol(svc, "bob@example.com", clock)
    bob = svc.principal_for_session(session.token, unsafe=False)
    assert bob.password_due
    with pytest.raises(FieldError) as same:
        svc.change_password(bob, PASSWORD, PASSWORD)
    assert same.value.code == "password_unchanged" and _due(db, uid) == 1

    svc.change_password(bob, PASSWORD, NEW)
    assert _due(db, uid) == 0
    assert not svc.principal_for_session(session.token, unsafe=False).password_due


def test_a_reset_by_an_admin_does_not_end_the_wait(svc, db):
    uid = _added(svc)
    svc.reset_password(ADMIN, uid, NEW)
    assert _due(db, uid) == 1


def test_a_person_who_chose_their_password_is_never_asked(svc, db):
    owner = svc.bootstrap_admin("owner@example.com", PASSWORD)
    assert _due(db, owner.id) == 0
    uid = _added(svc)
    with SqliteState(db) as state, state.transaction():
        svc.set_password_after_reset(
            state, uid, svc.hash_new_password(NEW, email=None, name=None), actor=f"user:{uid}"
        )
    assert _due(db, uid) == 0


def test_a_password_for_an_account_without_one_is_a_first_password(svc, db):
    with SqliteState(db) as state, state.transaction():
        uid = svc.add_person(
            state, "service:test", email="i@example.com", display_name="I", role=Role.VIEWER
        ).user.id
    svc.reset_password(ADMIN, uid, NEW)
    assert _due(db, uid) == 1


# ---- tokens and Telegram after a password change -----------------------------------


def _link_telegram(db, user_id):
    with SqliteState(db) as state:
        cols = {r["name"] for r in state.sql("PRAGMA table_info(telegram_links)")}
        assert {"chat_id", "user_id"} <= cols
        state.execute(
            "INSERT INTO telegram_links (chat_id, user_id, linked_at) VALUES ('77', ?, 'x')",
            [user_id],
        )


def test_end_every_token_and_the_telegram_link(svc, db):
    uid = add_user(db, "alice@example.com")
    other = add_user(db, "bob@example.com")
    alice, bob = (session_principal(u, Role.TRADER) for u in (uid, other))
    svc.create_token(alice, name="one", scopes=["read"])
    svc.create_token(alice, name="two", scopes=["read"])
    _, bobs = svc.create_token(bob, name="his", scopes=["read"])
    _link_telegram(db, uid)

    done = svc.end_other_access(alice, api_tokens=True, telegram=False)
    assert (done.api_tokens, done.telegram) == (2, False)
    assert _sql(db, "SELECT 1 FROM telegram_links")
    done = svc.end_other_access(alice, api_tokens=True, telegram=True)
    assert (done.api_tokens, done.telegram) == (0, True)
    assert not _sql(db, "SELECT 1 FROM telegram_links")
    assert svc.principal_for_bearer(bobs).user_id == other
    actions = {r["action"] for r in _sql(db, "SELECT action FROM audit_log")}
    assert {"auth.token.revoke_all", "telegram.unlink"} <= actions


def test_ending_access_needs_a_choice_and_a_fresh_second_factor(svc, db):
    uid = add_user(db, "alice@example.com")
    with pytest.raises(ValidationError):
        svc.end_other_access(session_principal(uid, Role.TRADER), api_tokens=False, telegram=False)
    stale = session_principal(uid, Role.TRADER, mfa_fresh=False)
    with pytest.raises(StepUpRequired):
        svc.end_other_access(stale, api_tokens=True, telegram=True)


# ---- sessions --------------------------------------------------------------------


def test_ending_sessions_needs_a_fresh_second_factor(svc, db, clock):
    add_user(db, "alice@example.com")
    session, _, _ = enrol(svc, "alice@example.com", clock)
    clock.advance(minutes=svc.settings.step_up_minutes + 1)
    alice = svc.principal_for_session(session.token, unsafe=False)
    [mine] = svc.list_sessions(alice)  # looking needs none
    with pytest.raises(StepUpRequired):
        svc.revoke_session(alice, mine.id)
    with pytest.raises(StepUpRequired):
        svc.revoke_other_sessions(alice)
    _, token = svc.create_token(
        session_principal(alice.user_id, Role.TRADER), name="t", scopes=["read"]
    )
    with pytest.raises(PermissionDenied):
        svc.revoke_other_sessions(svc.principal_for_bearer(token))


def test_the_shell_signs_out_one_person_or_everyone(svc, db, clock):
    ids = [add_user(db, f"{n}@example.com") for n in ("alice", "bob")]
    a, b = (enrol(svc, f"{n}@example.com", clock)[0] for n in ("alice", "bob"))
    assert svc.sign_out_from_shell("Alice@example.com", actor="service:cli") == 1
    with pytest.raises(NotAuthenticated):
        svc.principal_for_session(a.token, unsafe=False)
    assert svc.principal_for_session(b.token, unsafe=False).user_id == ids[1]

    pending = svc.login("alice@example.com", PASSWORD, ip="10.0.0.1")
    assert svc.sign_out_everyone_from_shell() == (1, 1)
    for token in (b.token, pending.session.token):
        with pytest.raises(NotAuthenticated):
            svc.session(token, unsafe=False)
    # Nobody is disabled: they sign in again.
    assert svc.login("bob@example.com", PASSWORD, ip="10.0.0.1").next_step == "verify"
    assert len(_sql(db, "SELECT 1 FROM audit_log WHERE action = 'auth.session.revoke_all'")) == 3
