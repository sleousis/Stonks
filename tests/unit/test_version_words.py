"""REQ-LEAD-LIB-7: what changed between two registered strategies, in words."""

from __future__ import annotations

import copy

from stonks.app.version_words import what_changed
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH as RULES
from tests.unit.flow.kit import DIP

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
HOLD = "stonks.strategies.examples.buy_and_hold:BuyAndHold"
MIX = "stonks.strategies.examples.fixed_mix:FixedMix"
STOP = "stonks.strategies.trailing_stop:TrailingStopWrapper"


def said(*args) -> list[str]:
    found = what_changed(*args)
    assert all(c.text.en and c.text.el for c in found)
    return [c.text.en for c in found]


def test_rules_are_compared_block_by_block():
    newer = copy.deepcopy(DIP)
    newer["indicators"][0]["period"] = 77
    [line] = said(RULES, {"spec": DIP}, RULES, {"spec": newer})
    assert line.endswith("to 77.")
    assert said(RULES, {"spec": DIP}, RULES, {"spec": DIP}) == []


def test_settings_say_what_they_went_from_and_to():
    old = {"ticker": "UP.US", "allocation": 1.0}
    assert said(HOLD, old, HOLD, {"ticker": "DOWN.US", "allocation": 0.5}) == [
        "“ticker” went from “UP.US” to “DOWN.US”.",
        "“allocation” went from 1 to 0.5.",
    ]


def test_a_missing_setting_counts_as_its_default():
    default = next(
        s.default for s in __import__("stonks.strategies.examples.momentum", fromlist=["x"])
        .Momentum.parameter_spec() if s.name == "lookback_days"
    )  # fmt: skip
    assert said(MOMENTUM, {}, MOMENTUM, {"lookback_days": default}) == []


def test_another_kind_of_strategy_names_both():
    [line] = said(HOLD, {}, MOMENTUM, {})
    assert line.startswith("It is now “") and "It was “" in line


def test_a_wrapped_strategy_says_the_change_inside():
    def wrapped(allocation: float) -> dict:
        return {"inner_class_path": HOLD, "inner_params": {"allocation": allocation}}

    assert said(STOP, wrapped(1.0), STOP, wrapped(0.5)) == ["“allocation” went from 1 to 0.5."]


def test_long_lists_are_counted_and_odd_values_only_named():
    old, new = {"xs": ["A", "B", "C", "D"], "deep": {"a": 1}}, {"xs": ["A"], "deep": {"a": 2}}
    assert said("nowhere:X", old, "nowhere:X", new) == [
        "“xs” went from 4 names to A.",
        "“deep” changed.",
    ]


def test_private_code_never_shows_its_settings():
    code = "stonks_user_strategies.mine:Mine"
    [line] = said(code, {"secret": 1}, code, {"secret": 2})
    assert "private" in line and "secret" not in line
    assert said(code, {"secret": 1}, code, {"secret": 1}) == []
    inner = {"inner_class_path": code, "inner_params": {"secret": 1}}
    other = {"inner_class_path": code, "inner_params": {"secret": 2}}
    assert "secret" not in " ".join(said(STOP, inner, STOP, other))
