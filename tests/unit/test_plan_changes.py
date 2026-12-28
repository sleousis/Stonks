"""Raising, re-mixing or automating a real-money plan needs a fresh second
factor, and pausing, lowering or ending it never does (REQ-LEAD-PLAN-8)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from stonks.accounts import Role
from stonks.app.plan_changes import PlanSnapshot, require_plan_change, step_up_reasons
from stonks.auth.errors import StepUpRequired
from stonks.auth.principal import ApiScope, Principal

BASE = PlanSnapshot(
    portfolio_id="pf_live",
    amount=200.0,
    currency="EUR",
    cadence="monthly",
    target={"VWCE.XETRA": 0.8, "AGGH.XETRA": 0.2},
    acts="ask",
    active=True,
)


def _trader(*, fresh: bool) -> Principal:
    return Principal.create(
        user_id="u1",
        kind="human",
        role=Role.TRADER,
        scopes=[ApiScope.READ, ApiScope.PAPER, ApiScope.TRADE],
        mfa_fresh=fresh,
        via="session",
    )


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"amount": 250.0}, "amount"),
        ({"target": {"VWCE.XETRA": 0.7, "AGGH.XETRA": 0.3}}, "mix"),
        ({"target": {"VWCE.XETRA": 1.0}}, "mix"),
        ({"target": "momentum"}, "mix"),
        ({"acts": "auto"}, "Automatic"),
        ({"cadence": "weekly"}, "often"),
        ({"currency": "USD"}, "currency"),
        ({"portfolio_id": "pf_other"}, "portfolio"),
    ],
)
def test_more_at_stake_needs_a_fresh_second_factor(change, why):
    after = replace(BASE, **change)
    reasons = step_up_reasons(BASE, after, real_money=True)
    assert reasons and any(why in r for r in reasons)
    with pytest.raises(StepUpRequired):
        require_plan_change(_trader(fresh=False), BASE, after, real_money=True)
    require_plan_change(_trader(fresh=True), BASE, after, real_money=True)


@pytest.mark.parametrize(
    "change",
    [
        {"active": False},  # pause or end
        {"amount": 150.0},  # lower
        {"acts": "remind"},  # less automatic
        {"cadence": "quarterly"},  # less often
        {"target": {"AGGH.XETRA": 0.2, "VWCE.XETRA": 0.8}},  # same mix, other order
        {},
    ],
)
def test_less_at_stake_never_needs_a_second_factor(change):
    after = replace(BASE, **change)
    assert step_up_reasons(BASE, after, real_money=True) == ()
    require_plan_change(_trader(fresh=False), BASE, after, real_money=True)


def test_ending_a_plan_never_needs_a_second_factor():
    require_plan_change(_trader(fresh=False), BASE, None, real_money=True)


def test_a_plan_without_real_money_never_needs_one():
    after = replace(BASE, amount=10_000.0, acts="auto", target={"AAPL.US": 1.0})
    assert step_up_reasons(BASE, after, real_money=False) == ()
    require_plan_change(_trader(fresh=False), BASE, after, real_money=False)


def test_resuming_an_automatic_plan_is_moving_it_to_automatic_again():
    paused = replace(BASE, acts="auto", active=False)
    resumed = replace(paused, active=True)
    assert step_up_reasons(paused, resumed, real_money=True)
    # resuming a plan that asks first puts nothing new at stake
    asks = replace(BASE, active=False)
    assert step_up_reasons(asks, replace(asks, active=True), real_money=True) == ()


def test_a_new_real_money_plan_needs_one():
    assert step_up_reasons(None, BASE, real_money=True)
    assert step_up_reasons(None, BASE, real_money=False) == ()
