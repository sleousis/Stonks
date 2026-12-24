"""The health report warns while real money has no deputy (REQ-OPS-ABS-1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role, UserRepository
from stonks.config import HealthConfig, Settings
from stonks.production import deputy_check as module
from stonks.production.deputy_check import deputy_check
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


@pytest.fixture
def real_money(monkeypatch):
    monkeypatch.setattr(module, "real_money_portfolios", lambda state, settings: ["pf_default"])


def _check(state):
    return deputy_check(state, Settings(), HealthConfig(), NOW)


def _deputy(state, *, signed_in: datetime | None, factor: bool = True) -> str:
    user = UserRepository(state).create(
        display_name="Secret Name", role=Role.DEPUTY, actor="service:test", email="d@example.com"
    )
    state.execute(
        "UPDATE users SET last_login_at = ?, mfa_enrolled_at = ? WHERE id = ?",
        [
            signed_in.isoformat() if signed_in else None,
            NOW.isoformat() if factor else None,
            user.id,
        ],
    )
    return user.id


def test_paper_only_needs_no_deputy(state):
    check = _check(state)
    assert check.ok and "no portfolio trades real money" in check.detail


def test_real_money_without_a_deputy_warns(state, real_money):
    check = _check(state)
    assert not check.ok and check.warning and "no deputy is named" in check.detail


def test_a_deputy_who_signed_in_lately_passes_and_is_not_named(state, real_money):
    _deputy(state, signed_in=NOW - timedelta(days=89))
    check = _check(state)
    assert check.ok and "Secret" not in check.detail and "@" not in check.detail


def test_90_days_away_warns(state, real_money):
    _deputy(state, signed_in=NOW - timedelta(days=90))
    check = _check(state)
    assert not check.ok and check.warning and "90 days ago" in check.detail


@pytest.mark.parametrize(
    ("signed_in", "factor"), [(None, True), (None, False), (NOW - timedelta(days=1), False)]
)
def test_a_deputy_who_could_not_sign_in_now_warns(state, real_money, signed_in, factor):
    _deputy(state, signed_in=signed_in, factor=factor)
    check = _check(state)
    assert not check.ok and "second factor" in check.detail


def test_a_disabled_deputy_does_not_count(state, real_money):
    user_id = _deputy(state, signed_in=NOW)
    UserRepository(state).set_status(user_id, "disabled", actor="service:test")
    assert "no deputy is named" in _check(state).detail


def test_a_deputy_row_can_never_hold_a_stronger_role(state):
    user_id = _deputy(state, signed_in=NOW)
    with pytest.raises(Exception, match="CHECK constraint"):
        state.execute("UPDATE users SET role = 'admin' WHERE id = ?", [user_id])
