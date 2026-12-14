"""The shared token's sunset, a busy state database at sign-in, failed
bearer tokens and their audit rows, and resetting every second factor at
once (REQ-ACCT-TOK-10, REQ-ACCT-OPS-5, REQ-API-AUTH-19, REQ-ACCT-OPS-7)."""

from __future__ import annotations

import sqlite3
import time

import pytest

from stonks.accounts import DEFAULT_OWNER_ID, Role
from stonks.auth import AuthSettings, NotAuthenticated, TooManyAttempts
from stonks.auth.errors import StateBusy
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import (
    PASSWORD,
    Clock,
    add_user,
    enrol,
    make_service,
    session_principal,
)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


@pytest.fixture
def clock():
    return Clock()


def _audit(db, action: str) -> list:
    with SqliteState(db) as state:
        return state.sql("SELECT * FROM audit_log WHERE action = ? ORDER BY id", [action])


# ---- REQ-ACCT-TOK-10: the shared token stops after its last version ----------------------


def test_the_shared_token_works_up_to_its_last_version(db):
    svc = make_service(db, legacy="legacy-token-123", version=lambda: "1.0.0")
    assert svc.principal_for_bearer("legacy-token-123").user_id == DEFAULT_OWNER_ID


def test_the_shared_token_is_refused_by_the_next_release(db):
    svc = make_service(db, legacy="legacy-token-123", version=lambda: "1.0.1")
    with pytest.raises(NotAuthenticated, match="personal API token"):
        svc.principal_for_bearer("legacy-token-123")


def test_the_last_version_is_a_setting(db):
    settings = AuthSettings(legacy_token_last_version="1.2.0")
    svc = make_service(db, legacy="legacy-token-123", version=lambda: "1.1.5", settings=settings)
    assert svc.principal_for_bearer("legacy-token-123").via == "legacy"
    assert svc.legacy_token_accepted() is True
    later = make_service(db, legacy="legacy-token-123", version=lambda: "1.10.0", settings=settings)
    assert later.legacy_token_accepted() is False


@pytest.mark.parametrize("version", ["1.0.1", "1.1.0", "2.0.0"])
def test_any_release_after_1_0_0_refuses_it_by_default(db, version):
    svc = make_service(db, version=lambda: version)  # no token set: same sentence
    with pytest.raises(NotAuthenticated, match=r"stopped working after version 1\.0\.0"):
        svc.principal_for_bearer("legacy-token-123")


# ---- REQ-ACCT-OPS-5: a busy state database is 503 with Retry-After, never a hang ---------


def test_sign_in_under_a_held_write_lock_answers_busy_within_the_timeout(db, monkeypatch):
    monkeypatch.setattr("stonks.store.state.BUSY_TIMEOUT_SECONDS", 0.3)
    add_user(db, "alice@example.com")
    svc = make_service(db)
    holder = sqlite3.connect(str(db), isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        started = time.monotonic()
        with pytest.raises(StateBusy) as caught:
            svc.login("alice@example.com", PASSWORD, ip="10.0.0.1")
        assert time.monotonic() - started < 5
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert caught.value.http_status == 503
    assert caught.value.code == "busy"
    assert int(caught.value.headers["Retry-After"]) >= 1
    # The lock is gone: the same sign-in works.
    assert svc.login("alice@example.com", PASSWORD, ip="10.0.0.1").next_step == "enrol"


def test_other_database_errors_are_not_called_busy(db):
    svc = make_service(db)
    with pytest.raises(sqlite3.OperationalError), svc._state() as state:
        state.execute("SELECT * FROM no_such_table")


# ---- REQ-API-AUTH-19: failed bearer tokens count per IP, token life is audited ----------


def test_failed_bearer_tokens_are_limited_per_client_ip(db, clock):
    svc = make_service(db, clock=clock)
    for _ in range(AuthSettings().max_failures):
        with pytest.raises(NotAuthenticated):
            svc.principal_for_bearer("stk_wrongwrongwrong_xxxx", ip="10.0.0.9")
    with pytest.raises(TooManyAttempts) as caught:
        svc.principal_for_bearer("stk_otherotherother_xxxx", ip="10.0.0.9")
    assert int(caught.value.headers["Retry-After"]) >= 1
    # Another address has its own count, and the window ends.
    with pytest.raises(NotAuthenticated):
        svc.principal_for_bearer("stk_wrongwrongwrong_xxxx", ip="10.0.0.10")
    clock.advance(minutes=AuthSettings().failure_window_minutes + 1)
    with pytest.raises(NotAuthenticated):
        svc.principal_for_bearer("stk_wrongwrongwrong_xxxx", ip="10.0.0.9")


def test_a_client_with_a_dead_token_does_not_lock_out_its_address(db):
    add_user(db, "alice@example.com")
    svc = make_service(db, legacy="legacy-token-123")
    for _ in range(AuthSettings().max_failures):
        with pytest.raises(NotAuthenticated):
            svc.principal_for_bearer("stk_wrongwrongwrong_xxxx", ip="10.0.0.9")
    assert svc.login("alice@example.com", PASSWORD, ip="10.0.0.9").next_step == "enrol"
    assert svc.principal_for_bearer("legacy-token-123", ip="10.0.0.9").via == "legacy"


def test_a_good_token_is_not_counted(db):
    uid = add_user(db, "alice@example.com")
    svc = make_service(db)
    _, token = svc.create_token(session_principal(uid, Role.TRADER), name="t", scopes=["read"])
    for _ in range(AuthSettings().max_failures + 2):
        assert svc.principal_for_bearer(token, ip="10.0.0.9").user_id == uid
    with SqliteState(db) as state:
        assert state.sql("SELECT COUNT(*) AS n FROM login_attempts")[0]["n"] == 0


def test_an_expired_token_is_audited_once(db, clock):
    uid = add_user(db, "alice@example.com")
    svc = make_service(db, clock=clock)
    p = session_principal(uid, Role.TRADER)
    info, token = svc.create_token(p, name="short", scopes=["read"], expires_in_days=1)
    clock.advance(days=2)
    for _ in range(3):
        with pytest.raises(NotAuthenticated, match="expired"):
            svc.principal_for_bearer(token)
    rows = _audit(db, "auth.token.expire")
    assert [(r["target_id"], r["actor"]) for r in rows] == [(info.id, f"user:{uid}")]
    assert _audit(db, "auth.token.create")
    svc.revoke_token(p, info.id)
    assert _audit(db, "auth.token.revoke")


# ---- REQ-ACCT-OPS-7: reset every second factor at once ----------------------------------


def test_reset_every_second_factor_sends_everyone_to_enrol_again(db, clock):
    a = add_user(db, "alice@example.com")
    b = add_user(db, "bob@example.com")
    add_user(db, "carol@example.com")  # never enrolled: nothing to reset
    svc = make_service(db, clock=clock)
    enrol(svc, "alice@example.com", clock)
    enrol(svc, "bob@example.com", clock)

    reset = svc.reset_all_mfa_from_shell(actor="service:cli")
    assert sorted(reset) == sorted([a, b])
    with SqliteState(db) as state:
        rows = state.sql("SELECT totp_secret_enc, mfa_enrolled_at FROM users WHERE kind = 'human'")
        codes = state.sql("SELECT COUNT(*) AS n FROM recovery_codes")[0]["n"]
        live = state.sql("SELECT COUNT(*) AS n FROM sessions WHERE revoked_at IS NULL")[0]["n"]
    assert all(r["totp_secret_enc"] is None and r["mfa_enrolled_at"] is None for r in rows)
    assert codes == 0 and live == 0
    assert {r["target_id"] for r in _audit(db, "auth.mfa.reset")} == {a, b}
    assert svc.login("alice@example.com", PASSWORD, ip="10.0.0.1").next_step == "enrol"
    assert svc.reset_all_mfa_from_shell(actor="service:cli") == []
