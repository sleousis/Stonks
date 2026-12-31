"""The paper days of the first live stage gate and of the path to real
money are the ones the follow itself shows: counted from
``portfolio_runs``."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.accounts import Scope, SubscriptionRepository
from stonks.core.clock import FixedClock
from stonks.production.live.gates import GateFacts, gate_report
from stonks.production.live.path import real_money_path
from stonks.production.live.settings import StageGateSettings
from stonks.production.portfolio_runs import PortfolioRun, record_run
from tests.paper_seed import seed_paper_days

PF = "pf_default"
CLOCK = FixedClock(datetime(2026, 9, 28, 22, 0, tzinfo=UTC))
SETTINGS = StageGateSettings()


def _follow(state, sid="s1", *, paper_since=None):
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES (?, 'x.Y', '{}', 'active', 'x', 'x')",
        [sid],
    )
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, paper_since,"
        " created_at, updated_at) SELECT ?, owner_id, ?, id, 'paper', ?, 'x', 'x'"
        " FROM portfolios WHERE id = ?",
        [f"sub_{sid}", sid, paper_since, PF],
    )
    return f"sub_{sid}"


def _breach(state, sub_id, day):
    record_run(
        state,
        PortfolioRun(
            tick_id="tick-breach",
            portfolio_id=PF,
            as_of=day,
            mode="paper",
            status="ok",
            risk_breached=True,
            paper_subscriptions=(sub_id,),
            started_at=f"{day}T22:00:00+00:00",
            finished_at=f"{day}T22:00:05+00:00",
        ),
    )


def _gate(state):
    report = gate_report(state, PF, facts=GateFacts(), settings=SETTINGS, clock=CLOCK)
    [check] = [c for c in report.checks if c.name == "paper_days"]
    path = real_money_path(
        state,
        PF,
        report=report,
        facts=GateFacts(),
        account_blockers=[],
        settings=SETTINGS,
        today=CLOCK.now().date(),
    )
    [item] = [i for i in path.items if i.key == "paper_days"]
    assert (item.value, item.state == "done") == (check.value, check.passed)
    return check


def _shown(state, sub_id):
    owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [PF])[0]["owner_id"]
    return (
        SubscriptionRepository(state)
        .get(Scope(user_id=owner, role="admin"), sub_id)
        .paper_days_completed
    )


@pytest.mark.parametrize(("days", "passed"), [(0, False), (19, False), (20, True), (30, True)])
def test_the_gate_and_the_path_count_the_days_the_follow_shows(state, days, passed):
    sub_id = _follow(state)
    seed_paper_days(state, sub_id, days)
    check = _gate(state)
    assert check.value == _shown(state, sub_id) == days
    assert check.passed is passed


def test_one_follow_short_of_its_days_holds_the_portfolio(state):
    seed_paper_days(state, _follow(state, "s1"), 20)
    seed_paper_days(state, _follow(state, "s2"), 7)
    check = _gate(state)
    assert not check.passed and check.value == 7
    assert check.detail == "short of paper days: s2"


def test_a_risk_breach_restarts_the_count_of_the_gate(state):
    sub_id = _follow(state)
    seed_paper_days(state, sub_id, 20, last=date(2026, 8, 31))
    _breach(state, sub_id, date(2026, 9, 1))
    check = _gate(state)
    assert not check.passed and check.value == _shown(state, sub_id) == 0


def test_days_before_the_last_switch_to_alerts_do_not_count(state):
    sub_id = _follow(state, paper_since="2026-08-27T22:00:00+00:00")  # a Thursday evening
    seed_paper_days(state, sub_id, 20, last=date(2026, 8, 31))
    check = _gate(state)
    assert not check.passed and check.value == _shown(state, sub_id) == 2
