"""The first-run guide offers a person only the steps their role can do
(REQ-ACCT-ID-14)."""

from __future__ import annotations

import pytest

from stonks.accounts import Role
from stonks.app.onboarding import STEP_PERMISSIONS, STEPS, steps_for
from stonks.auth.policy import POLICY, Permission, role_may


def test_every_step_names_the_permission_its_form_needs():
    assert set(STEP_PERMISSIONS) == set(STEPS)


@pytest.mark.parametrize("role", list(Role))
def test_a_step_shows_only_when_the_role_holds_its_permission(role):
    for step in STEPS:
        assert (step in steps_for(role)) == (role in POLICY[STEP_PERMISSIONS[step]].roles)


def test_a_viewer_gets_no_watchlist_step():
    assert steps_for(Role.VIEWER) == ("account", "portfolio", "follow", "alerts")
    assert steps_for(Role.TRADER) == steps_for(Role.ADMIN) == STEPS


def test_role_may_reads_the_policy():
    assert role_may(Role.VIEWER, Permission.PAPER_MANAGE)
    assert not role_may(Role.VIEWER, Permission.PORTFOLIO_MANAGE)
