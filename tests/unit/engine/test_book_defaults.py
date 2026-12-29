"""The intraday limits are always on for an engine book, and a person can
only tighten them (REQ-LEAD-INTRA-3)."""

from __future__ import annotations

import pytest

from stonks.config import RiskPolicy
from stonks.engine.book_checks import book_risk
from stonks.engine.book_defaults import SESSION_MINUTES, tightened, with_intraday_defaults
from stonks.production.rules.settings import RuleSettings


def policy(**rules) -> RiskPolicy:
    return RiskPolicy(rules=RuleSettings.model_validate(rules))


def test_every_intraday_rule_is_on_by_default():
    rules = with_intraday_defaults(RiskPolicy()).rules
    loss = rules.intraday_loss_limit
    assert (loss.max_loss, loss.hard_loss, loss.window_minutes) == (0.02, 0.03, SESSION_MINUTES)
    assert rules.intraday_drawdown.active and rules.intraday_order_rate.active
    assert rules.intraday_stale_data.max_bar_age_seconds == 180


def test_an_admin_s_value_takes_the_place_of_the_default():
    rules = with_intraday_defaults(
        policy(
            intraday_loss_limit={"max_loss": 0.05, "window_minutes": 60},
            intraday_order_rate={"max_orders_per_minute": 5},
        )
    ).rules
    assert rules.intraday_loss_limit.max_loss == 0.05
    assert rules.intraday_loss_limit.window_minutes == 60
    assert rules.intraday_order_rate.max_orders_per_minute == 5
    assert rules.intraday_order_rate.max_orders_per_day == 300


@pytest.mark.parametrize(("asked", "kept"), [(0.01, 0.01), (0.5, 0.02)])
def test_a_book_s_own_limit_only_tightens(asked, kept):
    base = with_intraday_defaults(RiskPolicy())
    loss = tightened(base, asked, False).rules.intraday_loss_limit
    assert loss.max_loss == kept
    assert loss.hard_loss == min(asked, 0.03)
    assert not loss.flatten
    assert tightened(base, asked, True).rules.intraday_loss_limit.flatten


def test_a_portfolio_can_tighten_but_not_loosen_the_limits(state):
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID as PF

    def with_limits(text: str) -> RiskPolicy:
        state.execute("UPDATE portfolios SET risk_policy_json = ? WHERE id = ?", [text, PF])
        return book_risk(state, PF, [], RiskPolicy())[0]

    loose = with_limits('{"rules": {"intraday_loss_limit": {"max_loss": 0.4}}}')
    assert loose.rules.intraday_loss_limit.max_loss == 0.02
    tight = with_limits('{"rules": {"intraday_loss_limit": {"max_loss": 0.005}}}')
    assert tight.rules.intraday_loss_limit.max_loss == 0.005
