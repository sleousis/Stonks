"""Deleting your own account: everything stops at once, the data goes seven
days later, and signing in before then keeps the account (REQ-ACCT-REG-9,
REQ-QUAL-OPEN-15)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role
from stonks.accounts.deletion import AccountDeletion
from stonks.accounts.erasure import AccountErasure, ErasureRefused
from stonks.ops.after_restore import secure_restored_state
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
TS = NOW.isoformat(timespec="seconds")


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


def _follow(state: SqliteState, uid: str, *, kind: str = "simulated") -> None:
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES ('pf_t', ?, 'My book', ?, ?)",
        [uid, kind, TS],
    )
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES ('bh', 'm:C', '{}', 'active', ?, ?)",
        [TS, TS],
    )
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, mode, portfolio_id,"
        " created_at, updated_at) VALUES ('sub_1', ?, 'bh', 'paper', 'pf_t', ?, ?)",
        [uid, TS, TS],
    )


def _order(state: SqliteState) -> None:
    state.execute(
        "INSERT INTO orders (client_id, strategy_id, ticker, side, quantity, order_type,"
        " status, created_at, updated_at, portfolio_id) VALUES ('o_work', 'bh', 'AAPL.US',"
        " 'buy', 10, 'limit', 'pending', ?, ?, 'pf_t')",
        [TS, TS],
    )


def _due(state: SqliteState, uid: str) -> str | None:
    return state.sql("SELECT deletion_due_at FROM users WHERE id = ?", [uid])[0][0]


def _email(state: SqliteState, uid: str) -> str | None:
    return state.sql("SELECT email FROM users WHERE id = ?", [uid])[0][0]


def test_a_request_stops_trading_at_once_and_keeps_the_data(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _follow(state, uid)
        _order(state)
        due = AccountDeletion(state, clock=lambda: NOW).request(uid, actor=f"user:{uid}")
        assert datetime.fromisoformat(due) == NOW + timedelta(days=7)
        assert state.sql("SELECT enabled FROM subscriptions")[0][0] == 0
        order = state.sql("SELECT status, state FROM orders")[0]
        assert (order["status"], order["state"]) == ("cancelled", "cancelled")
        assert _email(state, uid) == "t@example.com"
        actions = [r[0] for r in state.sql("SELECT action FROM audit_log")]
    assert "account.deletion_requested" in actions and "account.deleted" not in actions


def test_planned_slices_of_a_parent_order_are_never_sent(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _follow(state, uid)
        state.execute(
            "INSERT INTO algo_parents (client_id, portfolio_id, ticker, side, quantity, algo,"
            " order_json, window_start, window_end, created_at, updated_at) VALUES ('p1', 'pf_t',"
            " 'AAPL.US', 'buy', 10, 'twap', '{}', ?, ?, ?, ?)",
            [TS, TS, TS, TS],
        )
        state.execute(
            "INSERT INTO algo_slices (parent_client_id, seq, child_client_id, quantity,"
            " send_after) VALUES ('p1', 1, 'p1-1', 10, ?)",
            [TS],
        )
        AccountDeletion(state, clock=lambda: NOW).request(uid, actor=f"user:{uid}")
        assert state.sql("SELECT status FROM algo_slices")[0][0] == "skipped"
        assert state.sql("SELECT state FROM algo_parents")[0][0] == "cancelled"


def test_the_account_is_erased_after_seven_days_and_not_before(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        AccountDeletion(state, clock=lambda: NOW).request(uid, actor=f"user:{uid}")
        early = AccountDeletion(state, clock=lambda: NOW + timedelta(days=6, hours=23))
        assert early.run_due() == {"erased": 0, "blocked": 0, "failed": 0}
        assert _email(state, uid) == "t@example.com"
        late = AccountDeletion(state, clock=lambda: NOW + timedelta(days=7))
        assert late.run_due() == {"erased": 1, "blocked": 0, "failed": 0}
        assert _email(state, uid) is None and _due(state, uid) is None
        assert late.run_due() == {"erased": 0, "blocked": 0, "failed": 0}


def test_a_cancelled_deletion_never_runs(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        deletion = AccountDeletion(state, clock=lambda: NOW)
        assert deletion.cancel(uid, actor=f"user:{uid}") is False
        deletion.request(uid, actor=f"user:{uid}")
        assert deletion.cancel(uid, actor=f"user:{uid}") is True
        late = AccountDeletion(state, clock=lambda: NOW + timedelta(days=30))
        assert late.run_due() == {"erased": 0, "blocked": 0, "failed": 0}
        assert _email(state, uid) == "t@example.com"


def test_the_daily_cleanup_job_erases_what_is_due(db):
    from types import SimpleNamespace

    from stonks.auth.settings import AuthSettings
    from stonks.signup.cleanup import run_cleanup
    from stonks.signup.settings import SignupSettings

    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        AccountDeletion(state, clock=lambda: NOW).request(uid, actor=f"user:{uid}")
    settings = SimpleNamespace(
        state=SimpleNamespace(path=db),
        auth=AuthSettings(),
        accounts=SimpleNamespace(signup=SignupSettings()),
    )
    out = run_cleanup(settings, clock=lambda: NOW + timedelta(days=8))
    assert out["accounts_erased"] == 1 and out["deletions_blocked"] == 0


def test_a_blocked_request_changes_nothing(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _follow(state, uid, kind="broker")
        _order(state)
        with pytest.raises(ErasureRefused):
            AccountDeletion(state, clock=lambda: NOW).request(uid, actor=f"user:{uid}")
        assert state.sql("SELECT enabled FROM subscriptions")[0][0] == 1
        assert _due(state, uid) is None


def test_two_admins_cannot_both_leave(db):
    """An admin who asked to be deleted does not count as the one who stays."""
    one = add_user(db, "one@example.com", Role.ADMIN)
    two = add_user(db, "two@example.com", Role.ADMIN)
    with SqliteState(db) as state:
        state.execute("UPDATE users SET status = 'disabled' WHERE id NOT IN (?, ?)", [one, two])
        deletion = AccountDeletion(state, clock=lambda: NOW)
        deletion.request(one, actor=f"user:{one}")
        with pytest.raises(ErasureRefused) as exc:
            deletion.request(two, actor=f"user:{two}")
        assert exc.value.code == "last_admin"
        late = AccountDeletion(state, clock=lambda: NOW + timedelta(days=8))
        assert late.run_due() == {"erased": 1, "blocked": 0, "failed": 0}


def test_the_positions_that_stay_at_the_broker_are_listed(db):
    """ "These stay at your broker account": the newest sync only."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _follow(state, uid, kind="broker")
        for day, qty in (("2026-12-04", 1.0), ("2026-12-05", 4.0)):
            sid = state.execute(
                "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json,"
                " total_value, portfolio_id, source) VALUES (?, ?, 0, '{}', 0, 'pf_t', 'sync')",
                [TS, day],
            ).lastrowid
            state.execute(
                "INSERT INTO broker_positions (snapshot_id, portfolio_id, raw_symbol, ticker,"
                " quantity) VALUES (?, 'pf_t', 'AAPL', 'AAPL.US', ?)",
                [sid, qty],
            )
        assert AccountErasure(state).staying(uid) == [
            {"portfolio": "My book", "symbol": "AAPL.US", "quantity": 4.0}
        ]


# ---- after a restore ---------------------------------------------------------------------


def _copy(db, name):
    """A backup of ``db`` as it is now."""
    import sqlite3

    out = db.with_name(name)
    src, dst = sqlite3.connect(db), sqlite3.connect(out)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    return out


def test_a_restore_keeps_what_the_person_decided_after_the_backup(db):
    """A deletion asked for after the backup still runs, and one cancelled
    after it does not come back."""
    leaving = add_user(db, "leaving@example.com", Role.TRADER)
    staying = add_user(db, "staying@example.com", Role.TRADER)
    with SqliteState(db) as state:
        AccountDeletion(state, clock=lambda: NOW).request(staying, actor=f"user:{staying}")
    backup = _copy(db, "backup.sqlite")
    with SqliteState(db) as state:
        deletion = AccountDeletion(state, clock=lambda: NOW)
        deletion.cancel(staying, actor=f"user:{staying}")
        due = deletion.request(leaving, actor=f"user:{leaving}")
    later = NOW + timedelta(days=1)
    with SqliteState(backup) as state:
        secure_restored_state(state, backup_id="b1", deletions_from=db, now=later)
        assert _due(state, leaving) == due
        assert _due(state, staying) is None


def test_a_restore_without_the_old_state_starts_the_seven_days_again(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        AccountDeletion(state, clock=lambda: NOW).request(uid, actor=f"user:{uid}")
        later = NOW + timedelta(days=60)
        secure_restored_state(state, backup_id="b1", now=later)
        assert datetime.fromisoformat(str(_due(state, uid))) == later + timedelta(days=7)
