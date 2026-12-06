"""Real money stays locked for a self-registered account until the account
checks pass and an admin grants it (REQ-ACCT-REG-5, REQ-ACCT-REG-20,
REQ-QUAL-OPEN-5; Owner S1, S2)."""

from __future__ import annotations

import pytest

from stonks.accounts import Role, UserRepository
from stonks.accounts.consents import ConsentService
from stonks.accounts.models import Mode
from stonks.accounts.real_money import (
    ASK_ADMIN,
    RealMoneyLocked,
    real_money_blockers,
    real_money_status,
    require_real_money,
    set_real_money_grant,
)
from stonks.app.errors import ValidationError
from stonks.store.state import SqliteState

VERSIONS = {"terms": 1, "privacy": 1, "risk": 1}


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as st:
        st.migrate()
        yield st


def _self_user(state: SqliteState, *, verified=False, mfa=False, consents=False) -> str:
    uid = "usr_selfreg0001"
    state.execute(
        "INSERT INTO users (id, kind, email, display_name, role, timezone, created_at, origin,"
        " email_verified_at, mfa_enrolled_at)"
        " VALUES (?, 'human', 'ada@example.com', 'Ada', 'trader', 'UTC',"
        " '2026-12-01T00:00:00+00:00', 'self', ?, ?)",
        [
            uid,
            "2026-12-01T00:01:00+00:00" if verified else None,
            "2026-12-01T00:02:00+00:00" if mfa else None,
        ],
    )
    if consents:
        ConsentService(state).accept(uid, VERSIONS, VERSIONS, actor=f"user:{uid}")
    return uid


def _actions(state: SqliteState) -> list[str]:
    return [r["action"] for r in state.sql("SELECT action FROM audit_log ORDER BY id")]


def test_a_new_self_registered_account_lists_every_missing_item(state):
    uid = _self_user(state)
    assert real_money_blockers(state, uid, VERSIONS) == [
        "verify your email address",
        "set up an authenticator app",
        "accept the terms and the risk notice",
        ASK_ADMIN,
    ]
    with pytest.raises(RealMoneyLocked) as exc:
        require_real_money(state, uid, VERSIONS)
    assert exc.value.code == "real_money_locked"
    assert exc.value.problem_extensions()["blockers"][-1] == ASK_ADMIN


def test_after_the_checks_only_the_admin_grant_is_missing(state):
    """REQ-ACCT-REG-20: every refusal for a missing grant says to ask an admin."""
    uid = _self_user(state, verified=True, mfa=True, consents=True)
    assert real_money_blockers(state, uid, VERSIONS) == [ASK_ADMIN]


def test_a_newer_terms_version_locks_real_money_again(state):
    uid = _self_user(state, verified=True, mfa=True, consents=True)
    set_real_money_grant(state, uid, True, actor="user:usr_admin", reason="family member")
    assert real_money_blockers(state, uid, VERSIONS) == []
    assert real_money_blockers(state, uid, {**VERSIONS, "risk": 2}) == ["accept the risk notice"]


def test_the_grant_is_audited_with_its_reason_and_a_revoke_pauses_live_follows(state):
    uid = _self_user(state, verified=True, mfa=True, consents=True)
    status = set_real_money_grant(state, uid, True, actor="user:usr_admin", reason="my sister")
    assert status.granted and status.unlocked and status.granted_by == "usr_admin"
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES ('momentum', 'x.Y', '{}', 'active', '2026-12-01', '2026-12-01')"
    )
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES ('pf_ada', ?, 'Ada', 'broker', '2026-12-01')",
        [uid],
    )
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, created_at,"
        " updated_at) VALUES ('sub_1', ?, 'momentum', 'pf_ada', ?, '2026-12-01',"
        " '2026-12-01')",
        [uid, Mode.AUTO.value],
    )
    status = set_real_money_grant(state, uid, False, actor="user:usr_admin", reason="paused it")
    assert not status.granted and status.blockers == (ASK_ADMIN,)
    paused = state.sql("SELECT paused_reason FROM subscriptions WHERE id = 'sub_1'")
    assert paused[0]["paused_reason"] == "real_money_revoked"
    rows = state.sql(
        "SELECT action, details_json FROM audit_log WHERE action LIKE 'user.real_money%'"
        " ORDER BY id"
    )
    assert [r["action"] for r in rows] == ["user.real_money_granted", "user.real_money_revoked"]
    assert "my sister" in rows[0]["details_json"]


def test_a_grant_needs_a_reason(state):
    uid = _self_user(state)
    with pytest.raises(ValidationError):
        set_real_money_grant(state, uid, True, actor="user:usr_admin", reason=" ")
    assert "user.real_money_granted" not in _actions(state)


def test_admins_and_accounts_an_admin_created_hold_the_grant(state):
    repo = UserRepository(state)
    admin = repo.create(display_name="Admin", role=Role.ADMIN, actor="service:cli")
    trader = repo.create(display_name="Bob", role=Role.TRADER, actor="user:usr_admin")
    viewer = repo.create(display_name="Cy", role=Role.VIEWER, actor="user:usr_admin")
    assert real_money_blockers(state, admin.id) == []
    assert real_money_blockers(state, trader.id) == []
    assert real_money_status(state, trader.id).granted_by == "usr_admin"
    assert real_money_blockers(state, viewer.id) == ["real money needs the trader role"]
    # A revoke applies to them too.
    set_real_money_grant(state, trader.id, False, actor="user:usr_admin", reason="not now")
    assert real_money_blockers(state, trader.id) == [ASK_ADMIN]


def test_service_accounts_are_never_locked(state):
    assert real_money_blockers(state, "svc_scheduler") == []
