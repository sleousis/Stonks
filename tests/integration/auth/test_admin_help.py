"""What an admin can do to get a person back in (REQ-ACCT-PPL-9, -11):
sign them out everywhere and lift a lock-out. The person is told."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from stonks.accounts import Role
from stonks.app.errors import ConflictError, NotFoundError
from stonks.auth import (
    AuthService,
    AuthSettings,
    InvalidCredentials,
    PermissionDenied,
    StepUpRequired,
    TooManyAttempts,
    lockout,
)
from stonks.auth.notices import configured_notifier, notice_event
from stonks.notify.settings import NotifySettings
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import (
    FAST_HASHER,
    PASSWORD,
    Clock,
    add_user,
    enrol,
    session_principal,
)

PAT = "pat@example.com"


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


@pytest.fixture
def pat(db):
    return add_user(db, PAT)


@pytest.fixture
def boss(db):
    return session_principal(add_user(db, "boss@example.com", Role.ADMIN), Role.ADMIN)


def _audit(db, action):
    with SqliteState(db) as state:
        return [dict(r) for r in state.sql("SELECT * FROM audit_log WHERE action = ?", [action])]


def _fail(svc, times, email=PAT, ip="10.0.0.9"):
    for _ in range(times):
        with pytest.raises(InvalidCredentials):
            svc.login(email, "not the password at all", ip=ip)


# ---- unlock -----------------------------------------------------------------------


def test_unlock_lets_a_locked_person_try_again(db, svc, pat, boss, sent):
    _fail(svc, svc.settings.max_failures)
    with pytest.raises(TooManyAttempts):
        svc.login(PAT, PASSWORD, ip="10.0.0.9")
    assert svc.locked_seconds([PAT])[PAT] > 0

    assert svc.unlock_sign_in(boss, pat, ip="10.0.0.1") == svc.settings.max_failures

    assert svc.locked_seconds([PAT]) == {}
    # The same device too: its address counted the same tries.
    assert svc.login(PAT, PASSWORD, ip="10.0.0.9").user.id == pat
    [row] = _audit(db, "auth.unlock")
    assert row["actor"] == boss.actor and row["target_id"] == pat
    assert json.loads(row["details_json"]) == {"tries": svc.settings.max_failures, "addresses": 0}
    assert next(n.kind for n in sent if n.user_id == pat) == "sign_in_unlocked"


def test_unlock_keeps_the_failed_tries_on_record(db, svc, pat, boss):
    _fail(svc, 3)
    svc.unlock_sign_in(boss, pat)
    with SqliteState(db) as state:
        [row] = state.sql("SELECT COUNT(*) AS n FROM login_attempts WHERE success = 0")
    assert row["n"] == 3


def test_the_lock_counts_again_after_an_unlock(svc, pat, boss):
    _fail(svc, svc.settings.max_failures)
    svc.unlock_sign_in(boss, pat)
    _fail(svc, svc.settings.max_failures)
    with pytest.raises(TooManyAttempts):
        svc.login(PAT, PASSWORD, ip="10.0.0.9")


def test_unlock_frees_only_that_person(db, svc, pat, boss):
    add_user(db, "sam@example.com")
    _fail(svc, svc.settings.max_failures, email="sam@example.com", ip="10.0.0.7")
    _fail(svc, svc.settings.max_failures)
    svc.unlock_sign_in(boss, pat)
    assert set(svc.locked_seconds([PAT, "sam@example.com"])) == {"sam@example.com"}


def test_unlock_with_nothing_to_lift_changes_and_tells_nothing(db, svc, pat, boss, sent):
    assert svc.unlock_sign_in(boss, pat) == 0
    assert _audit(db, "auth.unlock") == [] and sent == []


HOME = "10.0.0.7"  # one household, one address
SAM = "sam@example.com"


def _refused(svc, email=PAT, ip=HOME):
    with pytest.raises(TooManyAttempts):
        svc.login(email, PASSWORD, ip=ip)


def test_unlock_opens_an_address_that_other_tries_lock(db, svc, pat, boss):
    """Clearing only Pat's own tries would report success and leave them out."""
    add_user(db, SAM)
    _fail(svc, 1, ip=HOME)
    _fail(svc, svc.settings.max_failures - 1, email=SAM, ip=HOME)
    _fail(svc, 1, email="kim@example.com", ip="10.0.0.8")
    _refused(svc)
    assert svc.unlock_sign_in(boss, pat) == 1  # four left: the address is open
    _fail(svc, 1, email=SAM, ip=HOME)
    _refused(svc)
    assert svc.locked_seconds([PAT])[PAT] > 0  # still seen after the first unlock

    assert svc.unlock_sign_in(boss, pat) == svc.settings.max_failures
    assert svc.locked_seconds([PAT]) == {}
    assert svc.login(PAT, PASSWORD, ip=HOME).user.id == pat
    details = json.loads(_audit(db, "auth.unlock")[-1]["details_json"])
    assert details == {"tries": svc.settings.max_failures, "addresses": 1}
    # Sam's own account is as locked as before, from any address.
    _refused(svc, email=SAM)
    _refused(svc, email=SAM, ip="10.0.0.200")


def test_a_person_refused_with_no_failed_try_of_their_own_is_seen(db, svc, pat, boss, clock):
    add_user(db, SAM)
    _fail(svc, svc.settings.max_failures, email=SAM, ip=HOME)
    assert svc.locked_seconds([PAT]) == {}  # Pat has not been there
    _refused(svc)
    assert svc.locked_seconds([PAT])[PAT] > 0
    assert svc.unlock_sign_in(boss, pat) == svc.settings.max_failures
    assert svc.login(PAT, PASSWORD, ip=HOME).user.id == pat


def test_a_refusal_never_makes_the_lock_longer(db, svc, pat, clock):
    _fail(svc, svc.settings.max_failures)
    for _ in range(3):
        _refused(svc, ip="10.0.0.9")
    clock.advance(minutes=svc.settings.failure_window_minutes, seconds=1)
    assert svc.locked_seconds([PAT]) == {}
    assert svc.login(PAT, PASSWORD, ip="10.0.0.9").user.id == pat


def test_refusals_stay_few(db, svc, clock, monkeypatch):
    monkeypatch.setattr(lockout, "REFUSALS_PER_ADDRESS", 3)
    _fail(svc, svc.settings.max_failures, email=SAM, ip=HOME)
    for n in range(6):
        _refused(svc, email=f"user{n}@example.com")
        _refused(svc, email=f"user{n}@example.com")
    with SqliteState(db) as state:
        rows = state.sql("SELECT email FROM login_refusals ORDER BY email")
    assert [r["email"] for r in rows] == [f"user{n}@example.com" for n in (3, 4, 5)]
    clock.advance(hours=2)
    _fail(svc, svc.settings.max_failures, email=SAM, ip="10.0.0.8")
    _refused(svc, email=SAM, ip="10.0.0.8")
    with SqliteState(db) as state:
        assert [r["ip"] for r in state.sql("SELECT ip FROM login_refusals")] == ["10.0.0.8"]


# ---- sign out everywhere ----------------------------------------------------------


def test_sign_out_everywhere_ends_every_session(db, svc, clock, pat, boss, sent):
    session, _, _ = enrol(svc, PAT, clock)
    sent.clear()
    assert svc.sign_out_person(boss, pat, ip="10.0.0.1") == 1
    with pytest.raises(Exception, match="signed out"):
        svc.session(session.token, unsafe=False)
    [row] = _audit(db, "auth.session.revoke_all")
    assert row["target_id"] == pat and json.loads(row["details_json"]) == {"count": 1}
    assert [(n.user_id, n.kind) for n in sent] == [(pat, "signed_out_by_admin")]


def test_an_admin_signs_themselves_out_from_profile(svc, boss):
    with pytest.raises(ConflictError, match="Profile"):
        svc.sign_out_person(boss, boss.user_id)


def test_both_need_an_admin_with_a_fresh_code(svc, pat):
    for act in (svc.sign_out_person, svc.unlock_sign_in):
        with pytest.raises(PermissionDenied):
            act(session_principal(pat, Role.TRADER), pat)
        with pytest.raises(StepUpRequired):
            act(session_principal("usr_x", Role.ADMIN, mfa_fresh=False), pat)
        with pytest.raises(NotFoundError):
            act(session_principal("usr_x", Role.ADMIN), "usr_nobody")


# ---- role and status changes are told ---------------------------------------------


def test_a_role_or_status_change_tells_the_person(svc, pat, boss, sent):
    svc.update_user(boss, pat, role=Role.VIEWER)
    svc.update_user(boss, pat, status="disabled")
    svc.update_user(boss, pat, status="active")
    svc.update_user(boss, pat, status="active", role=Role.VIEWER)  # no change, no notice
    assert [n.kind for n in sent] == ["role_changed", "account_disabled", "account_enabled"]


def test_every_notice_reaches_the_person_through_the_real_router(db, clock, pat, boss):
    """The router skips accounts that are not active, so the notice about a
    disable has to be queued before the account is disabled."""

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
    svc.update_user(boss, pat, role=Role.VIEWER)
    svc.update_user(boss, pat, status="disabled")
    svc.update_user(boss, pat, status="active")
    _fail(svc, 1)
    svc.unlock_sign_in(boss, pat)
    with SqliteState(db) as state:
        rows = state.sql("SELECT user_id, title FROM notification_outbox ORDER BY id")
    assert [(r["user_id"], r["title"]) for r in rows] == [
        (pat, "Your role was changed"),
        (pat, "Your account was disabled"),
        (pat, "Your account was enabled"),
        (pat, "Your sign-in was unlocked"),
    ]


def test_an_admin_change_never_says_not_you(svc, pat, boss, sent):
    svc.update_user(boss, pat, role=Role.VIEWER)
    event = notice_event(sent[0])
    assert event.title == "Your role was changed"
    assert event.body == "An admin made your account a viewer account."
    assert event.audience.user_ids == (pat,) or pat in str(event.audience)
