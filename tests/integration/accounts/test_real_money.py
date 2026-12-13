"""Real money waits for the checks each person clears alone, and no admin
has a part in it (REQ-ACCT-REG-5, REQ-ACCT-REG-20, REQ-QUAL-OPEN-5; Owner
S1, S10)."""

from __future__ import annotations

import json

import pytest

from stonks.accounts import Role, UserRepository
from stonks.accounts.consents import ConsentService
from stonks.accounts.real_money import (
    RealMoneyLocked,
    real_money_blockers,
    real_money_status,
    require_real_money,
)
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


def test_a_new_self_registered_account_lists_every_missing_item(state):
    uid = _self_user(state)
    assert real_money_blockers(state, uid, VERSIONS) == [
        "verify your email address",
        "set up an authenticator app",
        "accept the terms and the risk notice",
    ]
    with pytest.raises(RealMoneyLocked) as exc:
        require_real_money(state, uid, VERSIONS)
    assert exc.value.code == "real_money_locked"
    assert "admin" not in str(exc.value)
    # Going on with running trades changes nothing for them.
    assert len(real_money_blockers(state, uid, VERSIONS, continuing=True)) == 3


def test_a_trader_clears_every_check_alone(state):
    """REQ-ACCT-REG-20 (Owner S10): nothing waits for an admin, and an old
    revoke no longer counts."""
    uid = _self_user(state, verified=True, mfa=True, consents=True)
    assert real_money_blockers(state, uid, VERSIONS) == []
    assert real_money_status(state, uid, VERSIONS).unlocked
    require_real_money(state, uid, VERSIONS)


def test_a_newer_terms_version_locks_real_money_again(state):
    uid = _self_user(state, verified=True, mfa=True, consents=True)
    newer = {**VERSIONS, "risk": 2}
    assert real_money_blockers(state, uid, newer) == ["accept the risk notice"]
    assert real_money_blockers(state, uid, newer, continuing=True) == ["accept the risk notice"]


def test_an_account_an_admin_created_accepts_the_risk_notice_first(state):
    """The next new step asks for it. Trading that runs already goes on."""
    repo = UserRepository(state)
    for role in (Role.ADMIN, Role.TRADER):
        user = repo.create(display_name="Bob", role=role, actor="user:usr_admin")
        assert real_money_blockers(state, user.id, VERSIONS) == [
            "accept the terms and the risk notice"
        ]
        assert real_money_blockers(state, user.id, VERSIONS, continuing=True) == []
        ConsentService(state).accept(user.id, VERSIONS, VERSIONS, actor=f"user:{user.id}")
        assert real_money_blockers(state, user.id, VERSIONS) == []


def test_a_viewer_needs_the_trader_role(state):
    viewer = UserRepository(state).create(
        display_name="Cy", role=Role.VIEWER, actor="user:usr_admin"
    )
    assert real_money_blockers(state, viewer.id, VERSIONS, continuing=True) == [
        "real money needs the trader role"
    ]


def test_creating_a_person_writes_no_grant(state):
    user = UserRepository(state).create(
        display_name="Bob", role=Role.TRADER, actor="user:usr_admin"
    )
    [row] = state.sql(
        "SELECT real_money_granted_at, real_money_granted_by FROM users WHERE id = ?", [user.id]
    )
    assert (row["real_money_granted_at"], row["real_money_granted_by"]) == (None, None)
    [audit] = state.sql("SELECT details_json FROM audit_log WHERE target_id = ?", [user.id])
    assert json.loads(audit["details_json"]) == {"role": "trader"}


def test_service_accounts_are_never_locked(state):
    assert real_money_blockers(state, "svc_scheduler") == []
