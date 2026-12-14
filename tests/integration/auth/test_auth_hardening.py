"""The lifetime cap on wrong codes (REQ-ACCT-MFA-10), unused tokens
(REQ-ACCT-TOK-9), the token use log (REQ-API-AUTH-20) and audited admin
reads (REQ-ACCT-TEN-7), at the service."""

from __future__ import annotations

import json
from datetime import timedelta

import pyotp
import pytest

from stonks.accounts import Role
from stonks.app.errors import NotFoundError
from stonks.auth import InvalidCredentials, MfaLocked, PermissionDenied
from stonks.auth.mfa_recovery import RecoveryRequests
from stonks.auth.service import AuthService
from stonks.auth.token_uses import KEEP_USES
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import Clock, add_user, enrol, make_service, session_principal

EMAIL = "alice@example.com"


@pytest.fixture
def path(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def svc(path, clock) -> AuthService:
    return make_service(path, clock=clock)


def _rows(path, query: str, params=()):
    with SqliteState(path) as state:
        return [dict(r) for r in state.sql(query, list(params))]


def _pending(svc: AuthService):
    login = svc.login(EMAIL, "correct horse battery staple", ip="10.0.0.1")
    return svc.session(login.session.token, unsafe=False)


def _wrong(svc: AuthService, info, clock: Clock, times: int) -> None:
    """``times`` wrong codes, slow enough never to meet the window limit."""
    for _ in range(times):
        clock.advance(minutes=4)
        with pytest.raises(InvalidCredentials):
            svc.verify_mfa(info, code="000000", ip="10.0.0.1")


# ---- REQ-ACCT-MFA-10 -----------------------------------------------------------


def test_the_hundredth_wrong_code_in_a_row_locks_codes_until_an_admin_resets(path, svc, clock):
    uid = add_user(path, EMAIL)
    session, secret, codes = enrol(svc, EMAIL, clock)
    info = svc.session(session.token, unsafe=False)
    with SqliteState(path) as state:
        state.execute("UPDATE users SET mfa_failures = 98 WHERE id = ?", [uid])
    _wrong(svc, info, clock, 1)
    clock.advance(minutes=20)
    with pytest.raises(MfaLocked):
        svc.verify_mfa(info, code="000000")

    # A right app code and a right recovery code are refused too, and the
    # recovery code is not spent.
    clock.advance(minutes=20)
    with pytest.raises(MfaLocked):
        svc.verify_mfa(info, code=pyotp.TOTP(secret).at(clock()))
    with pytest.raises(MfaLocked):
        svc.verify_mfa(info, recovery_code=codes[0])
    assert not _rows(path, "SELECT 1 FROM recovery_codes WHERE used_at IS NOT NULL")
    assert len(_rows(path, "SELECT 1 FROM audit_log WHERE action = 'auth.mfa.locked'")) == 1

    admin = session_principal(add_user(path, "root@example.com", Role.ADMIN), Role.ADMIN)
    assert {u.user.id: u.mfa_locked for u in svc.list_users(admin)}[uid] is True
    svc.reset_mfa(admin, uid)
    assert {u.user.id: u.mfa_locked for u in svc.list_users(admin)}[uid] is False
    clock.advance(minutes=20)
    enrol(svc, EMAIL, clock)


def test_a_right_code_starts_the_count_again_and_a_password_does_not(path, svc, clock):
    uid = add_user(path, EMAIL)
    session, secret, _ = enrol(svc, EMAIL, clock)
    info = svc.session(session.token, unsafe=False)

    def failures() -> int:
        return _rows(path, "SELECT mfa_failures FROM users WHERE id = ?", [uid])[0]["mfa_failures"]

    _wrong(svc, info, clock, 3)
    _pending(svc)
    assert failures() == 3
    clock.advance(minutes=20)
    svc.verify_mfa(info, code=pyotp.TOTP(secret).at(clock()))
    assert failures() == 0


def test_a_wrong_recovery_code_counts_toward_the_cap(path, svc, clock):
    uid = add_user(path, EMAIL)
    session, _, _ = enrol(svc, EMAIL, clock)
    info = svc.session(session.token, unsafe=False)
    with pytest.raises(InvalidCredentials):
        svc.verify_mfa(info, recovery_code="aaaa-bbbb")
    [row] = _rows(path, "SELECT mfa_failures FROM users WHERE id = ?", [uid])
    assert row["mfa_failures"] == 1


def test_codes_of_a_password_reset_count_toward_the_cap_and_stop_at_the_lock(path, svc, clock):
    uid = add_user(path, EMAIL)
    _, secret, codes = enrol(svc, EMAIL, clock)
    with SqliteState(path) as state:
        state.execute("UPDATE users SET mfa_failures = 99 WHERE id = ?", [uid])
    with pytest.raises(MfaLocked):
        svc.check_reset_factor(uid, code="000000", recovery_code=None)
    clock.advance(minutes=20)
    with pytest.raises(MfaLocked):
        svc.check_reset_factor(uid, code=pyotp.TOTP(secret).at(clock()), recovery_code=None)
    with pytest.raises(MfaLocked):
        svc.check_reset_factor(uid, code=None, recovery_code=codes[0])
    assert not _rows(path, "SELECT 1 FROM recovery_codes WHERE used_at IS NOT NULL")


def test_a_recovered_second_factor_starts_unlocked(path, svc, clock):
    uid = add_user(path, EMAIL)
    enrol(svc, EMAIL, clock)
    with SqliteState(path) as state:
        state.execute(
            "UPDATE users SET mfa_failures = 100, mfa_locked_at = ? WHERE id = ?",
            [clock().isoformat(), uid],
        )
        RecoveryRequests(state).start(uid, now=clock(), due=clock() + timedelta(hours=1))
    clock.advance(minutes=90)
    _pending(svc)
    [row] = _rows(path, "SELECT mfa_failures, mfa_locked_at FROM users WHERE id = ?", [uid])
    assert (row["mfa_failures"], row["mfa_locked_at"]) == (0, None)


# ---- REQ-ACCT-TOK-9 ------------------------------------------------------------


def test_a_token_unused_for_90_days_is_flagged(path, svc, clock):
    uid = add_user(path, EMAIL)
    owner = session_principal(uid, Role.TRADER)
    admin = session_principal(add_user(path, "root@example.com", Role.ADMIN), Role.ADMIN)
    _, used = svc.create_token(owner, name="used", scopes=["read"])
    svc.create_token(owner, name="never", scopes=["read"])
    gone, _ = svc.create_token(owner, name="revoked", scopes=["read"])
    svc.create_token(owner, name="short", scopes=["read"], expires_in_days=30)
    svc.revoke_token(owner, gone.id)

    def flags() -> dict[str, bool]:
        return {t.name: t.stale for t in svc.list_tokens(owner)}

    def count() -> int:
        return {u.user.id: u.stale_tokens for u in svc.list_users(admin)}[uid]

    clock.advance(days=89)
    svc.principal_for_bearer(used)
    assert not any(flags().values())
    assert count() == 0
    clock.advance(days=1)
    # Expired and revoked tokens open nothing, so they are never flagged.
    assert flags() == {"used": False, "never": True, "revoked": False, "short": False}
    assert count() == 1
    clock.advance(days=89)
    assert flags()["used"] is True
    assert count() == 2


# ---- REQ-API-AUTH-20 -----------------------------------------------------------


def test_the_last_uses_of_a_token_are_kept_and_capped(path, svc, clock):
    uid = add_user(path, EMAIL)
    owner = session_principal(uid, Role.TRADER)
    info, token = svc.create_token(owner, name="script", scopes=["read"])
    svc.principal_for_bearer(token, ip="10.0.0.7", route_group="portfolio")
    # The same address and area within a minute is the same use.
    clock.advance(seconds=30)
    svc.principal_for_bearer(token, ip="10.0.0.7", route_group="portfolio")
    svc.principal_for_bearer(token, ip="8.8.8.8", route_group="portfolio")
    svc.principal_for_bearer(token, ip="8.8.8.8", route_group="orders")
    uses = svc.token_uses(owner, info.id)
    assert [(u.ip, u.route_group) for u in uses] == [
        ("8.8.8.8", "orders"),
        ("8.8.8.8", "portfolio"),
        ("10.0.0.7", "portfolio"),
    ]
    assert uses[0].place == "Internet"

    for _ in range(KEEP_USES + 5):
        clock.advance(minutes=2)
        svc.principal_for_bearer(token, ip="10.0.0.7", route_group="portfolio")
    assert len(svc.token_uses(owner, info.id)) == KEEP_USES == 20
    assert _rows(path, "SELECT COUNT(*) AS n FROM api_token_uses")[0]["n"] == KEEP_USES


def test_a_refused_token_leaves_no_use(path, svc, clock):
    owner = session_principal(add_user(path, EMAIL), Role.TRADER)
    info, token = svc.create_token(owner, name="script", scopes=["read"])
    svc.revoke_token(owner, info.id)
    with pytest.raises(Exception, match="not_authenticated"):
        svc.principal_for_bearer(token, ip="10.0.0.7", route_group="portfolio")
    assert svc.token_uses(owner, info.id) == []


def test_another_persons_token_uses_read_as_not_found(path, svc):
    owner = session_principal(add_user(path, EMAIL), Role.TRADER)
    info, _ = svc.create_token(owner, name="script", scopes=["read"])
    admin = session_principal(add_user(path, "root@example.com", Role.ADMIN), Role.ADMIN)
    with pytest.raises(NotFoundError):
        svc.token_uses(admin, info.id)


# ---- REQ-ACCT-TEN-7 ------------------------------------------------------------


def test_reading_the_people_list_is_audited(path, svc):
    add_user(path, EMAIL)
    admin_id = add_user(path, "root@example.com", Role.ADMIN)
    admin = session_principal(admin_id, Role.ADMIN)
    svc.list_users(admin, ip="10.0.0.9")
    [row] = _rows(path, "SELECT * FROM audit_log WHERE action = 'admin.read.users'")
    assert row["actor"] == f"user:{admin_id}" and row["ip"] == "10.0.0.9"
    assert json.loads(row["details_json"]) == {"count": 3}
    with pytest.raises(PermissionDenied):
        svc.list_users(session_principal(admin_id, Role.VIEWER))
    assert len(_rows(path, "SELECT 1 FROM audit_log WHERE action = 'admin.read.users'")) == 1
