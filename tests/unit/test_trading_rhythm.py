"""How often a strategy decides, read off its settings (REQ-LEAD-LIB-1)."""

from __future__ import annotations

import copy

import pytest

from stonks.lab.catalog import strategy_catalog
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.trading_rhythm import trading_rhythm
from tests.integration.app.test_studio import TREND


@pytest.mark.parametrize(
    ("strategy", "params", "rhythm"),
    [
        ("buy_and_hold", {}, "once"),
        ("momentum", {}, "daily"),
        ("ath_trend", {}, "weekly"),
        ("stocks_on_the_move", {}, "weekly"),
        ("dual_momentum", {}, "monthly"),
        ("tsmom", {}, "monthly"),
        ("tsmom", {"rebalance": "daily"}, "daily"),
        ("fixed_mix", {}, "quarterly"),
        ("fixed_mix", {"rhythm": "never"}, "once"),
        ("factor_strategy", {}, "monthly"),
        ("factor_strategy", {"rebalance_months": "3,6,9,12"}, "quarterly"),
        ("factor_strategy", {"rebalance_months": "6,12"}, "half_yearly"),
        ("factor_strategy", {"rebalance_months": "12"}, "yearly"),
        ("intraday_orb", {}, "intraday"),
    ],
)
def test_the_rhythm_of_a_built_in_strategy(strategy, params, rhythm):
    assert trading_rhythm(strategy_catalog()[strategy](params)) == rhythm


@pytest.mark.parametrize(("interval", "rhythm"), [("1d", "daily"), ("1h", "intraday")])
def test_a_rule_strategy_has_the_rhythm_of_its_bars(interval, rhythm):
    spec = copy.deepcopy(TREND) | {"interval": interval}
    assert trading_rhythm(RuleStrategy({"spec": spec})) == rhythm


def test_a_wrapper_has_the_rhythm_of_the_strategy_inside():
    wrapped = strategy_catalog()["trailing_stop"](
        {
            "inner_class_path": "stonks.strategies.examples.dual_momentum:DualMomentum",
            "inner_params": {},
        }
    )
    assert trading_rhythm(wrapped) == "monthly"
