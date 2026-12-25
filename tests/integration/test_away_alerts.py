"""A trader away from a portfolio that trades real money (REQ-OPS-ABS-5).

Owner OPS13 and S10: only the person whose own portfolio trades real money
hears about their own absence. Nobody's absence, an admin's included, stops
or limits anyone's trading.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.config import HealthConfig
from stonks.core.clock import FixedClock
from stonks.production.absence import alert_away_traders, away_traders
from stonks.production.halts import active_halts, run_health
from stonks.production.live.stages import change_stage

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _iso(when: datetime) -> str:
    return when.isoformat()


def _seen(state, user_id: str, *, login: datetime | None, created: datetime) -> None:
    state.execute(
        "UPDATE users SET last_login_at = ?, created_at = ? WHERE id = ?",
        [_iso(login) if login else None, _iso(created), user_id],
    )


def _live(state, pid: str) -> None:
    clock = FixedClock(NOW - timedelta(days=60))
    for stage in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state,
            pid,
            stage,
            actor="u",
            reason="r",
            gate_report={"target": stage, "passed": True},
            clock=clock,
        )


@pytest.fixture
def people(state):
    repo = UserRepository(state)
    bob = repo.create(display_name="Bob", role=Role.TRADER, actor="service:system")
    ada = repo.create(display_name="Ada", role=Role.ADMIN, actor="service:system")
    long_ago = NOW - timedelta(days=200)
    _seen(state, bob.id, login=NOW - timedelta(days=15), created=long_ago)
    _seen(state, ada.id, login=NOW - timedelta(days=100), created=long_ago)
    pf = PortfolioRepository(state).create(
        Scope(user_id=bob.id, role=Role.TRADER), name="Growth", kind="broker"
    )
    return bob.id, ada.id, pf.id


def _outbox(state, user_id: str) -> list[dict]:
    return [
        dict(r) for r in state.sql("SELECT * FROM notification_outbox WHERE user_id = ?", [user_id])
    ]


def test_a_trader_away_14_days_from_real_money_gets_one_high_alert(state, people):
    bob, ada, pid = people
    _live(state, pid)
    alert_away_traders(state, HealthConfig(), NOW)
    [alert] = _outbox(state, bob)
    assert alert["urgency"] == "high"
    assert "15 days" in alert["body"] and "Growth" in alert["body"]
    assert _outbox(state, ada) == []


def test_two_real_money_portfolios_share_one_alert(state, people):
    bob, _, pid = people
    other = PortfolioRepository(state).create(
        Scope(user_id=bob, role=Role.TRADER), name="Income", kind="broker"
    )
    _live(state, pid)
    _live(state, other.id)
    alert_away_traders(state, HealthConfig(), NOW)
    [alert] = _outbox(state, bob)
    assert alert["urgency"] == "high"
    assert "Growth, Income trade" in alert["body"]
    assert "They keep trading. Sign in to check them." in alert["body"]


def test_paper_only_is_never_an_absence(state, people):
    bob, _, _ = people
    assert away_traders(state, HealthConfig(), NOW) == []
    alert_away_traders(state, HealthConfig(), NOW)
    assert _outbox(state, bob) == []


def test_13_days_away_is_not_yet_an_absence(state, people):
    bob, _, pid = people
    _live(state, pid)
    _seen(state, bob, login=NOW - timedelta(days=13), created=NOW - timedelta(days=200))
    alert_away_traders(state, HealthConfig(), NOW)
    assert _outbox(state, bob) == []


def test_the_days_are_a_setting(state, people):
    bob, _, pid = people
    _live(state, pid)
    alert_away_traders(state, HealthConfig(trader_away_days=30), NOW)
    assert _outbox(state, bob) == []
    alert_away_traders(state, HealthConfig(trader_away_days=10), NOW)
    assert len(_outbox(state, bob)) == 1


def test_a_rerun_sends_nothing_twice_and_a_week_later_reminds(state, people):
    bob, _, pid = people
    _live(state, pid)
    alert_away_traders(state, HealthConfig(), NOW)
    alert_away_traders(state, HealthConfig(), NOW + timedelta(hours=6))
    assert len(_outbox(state, bob)) == 1
    alert_away_traders(state, HealthConfig(), NOW + timedelta(days=7))
    assert len(_outbox(state, bob)) == 2


def test_using_the_console_counts_as_being_there(state, people):
    bob, _, pid = people
    _live(state, pid)
    state.execute(
        "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
        " expires_at, mfa_verified_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            "h1",
            bob,
            "c1",
            _iso(NOW - timedelta(days=15)),
            _iso(NOW - timedelta(days=1)),
            _iso(NOW + timedelta(days=1)),
            _iso(NOW - timedelta(days=15)),
        ],
    )
    assert away_traders(state, HealthConfig(), NOW) == []


def test_never_signed_in_counts_from_the_day_the_account_was_made(state, people):
    bob, _, pid = people
    _live(state, pid)
    _seen(state, bob, login=None, created=NOW - timedelta(days=20))
    [away] = away_traders(state, HealthConfig(), NOW)
    assert away.user_id == bob and away.days == 20


def test_a_disabled_person_is_left_out(state, people):
    bob, _, pid = people
    _live(state, pid)
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [bob])
    assert away_traders(state, HealthConfig(), NOW) == []


def test_the_health_run_alerts_and_stops_nobody(state, people):
    bob, ada, pid = people
    _live(state, pid)
    # The same health run with nobody away gives the halts the report alone
    # opens (no lake here, so the operational halt for lake_open).
    run_health(state, None, [], HealthConfig(trader_away_days=10_000), now=NOW)
    baseline = active_halts(state, NOW.date(), portfolio_id=pid, user_id=bob)
    assert _outbox(state, bob) == []
    report = run_health(state, None, [], HealthConfig(), now=NOW)
    assert len(_outbox(state, bob)) == 1
    assert _outbox(state, ada) == []
    # Nobody's absence, the admin's included, stops or limits trading.
    halts = active_halts(state, NOW.date(), portfolio_id=pid, user_id=bob)
    assert [h.id for h in halts] == [h.id for h in baseline]
    assert all(h.user_id is None and h.portfolio_id is None for h in halts)
    assert not any("away" in (h.reason or "") for h in halts)
    # The report every admin reads says nothing about who is away.
    assert not any("away" in c.name for c in report.checks)
    assert "Bob" not in str(report) and bob not in str(report)


def test_a_failing_alert_never_breaks_the_health_run(state, people, monkeypatch):
    _, _, pid = people
    _live(state, pid)

    def boom(*_a, **_k):
        raise RuntimeError("router down")

    monkeypatch.setattr("stonks.production.absence._publish", boom)
    run_health(state, None, [], HealthConfig(), now=NOW)
