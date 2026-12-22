"""What a rule spec means, apart from how it is written (REQ-FLOW-HONEST-15)."""

from __future__ import annotations

import copy

import pytest

from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH, RuleStrategy
from stonks.strategies.rules import TEMPLATES, spec
from stonks.strategies.rules.meaning import FIELDS, meaning_hash, rule_inside, shipped_meanings
from stonks.strategies.trailing_stop import TrailingStopWrapper

BASE = {
    "version": 1,
    "name": "trend",
    "indicators": [
        {"id": "fast", "kind": "sma", "period": 5},
        {"id": "slow", "kind": "sma", "period": 20},
        {"id": "move", "kind": "roc", "period": 10},
    ],
    "entry": {
        "type": "all",
        "conditions": [
            {
                "type": "compare",
                "left": {"type": "indicator", "id": "fast"},
                "op": ">",
                "right": {"type": "indicator", "id": "slow"},
            },
            {
                "type": "compare",
                "left": {"type": "indicator", "id": "move"},
                "op": ">",
                "right": {"type": "constant", "value": 0},
            },
        ],
    },
    "rank": {"by": "fast"},
}


def _changed(**fields):
    return copy.deepcopy(BASE) | fields


def test_names_notes_and_order_do_not_change_the_meaning():
    entry = copy.deepcopy(BASE["entry"])
    entry["conditions"].reverse()
    same = [
        _changed(name="other", description="my notes", hypothesis="it just works"),
        _changed(indicators=list(reversed(BASE["indicators"])), entry=entry),
    ]
    assert {meaning_hash(s) for s in same} == {meaning_hash(BASE)}


def test_indicator_ids_aliases_and_unused_indicators_do_not_change_it():
    renamed = _changed(
        indicators=[
            {"id": "a", "kind": "sma", "period": 5, "source": "close"},
            {"id": "b", "kind": "sma", "period": 20},
            {"id": "c", "kind": "trailing_return", "period": 10},
            {"id": "unused", "kind": "rsi", "period": 14},
        ],
        entry={
            "type": "all",
            "conditions": [
                {
                    "type": "compare",
                    "left": {"type": "indicator", "id": "b"},
                    "op": "<",
                    "right": {"type": "indicator", "id": "a"},
                },
                {
                    "type": "all",
                    "conditions": [
                        {
                            "type": "compare",
                            "left": {"type": "constant", "value": 0.0},
                            "op": "<",
                            "right": {"type": "indicator", "id": "c"},
                        }
                    ],
                },
            ],
        },
        rank={"by": "a"},
    )
    assert meaning_hash(renamed) == meaning_hash(BASE)


def test_settings_that_change_nothing_do_not_change_it():
    assert meaning_hash(_changed(sizing={"max_positions": 5, "top_k": 5})) == meaning_hash(BASE)
    assert meaning_hash(_changed(risk={"trailing_stop_period": 30})) == meaning_hash(BASE)


@pytest.mark.parametrize(
    "fields",
    [
        {"interval": "1w"},
        {"universe": {"asset_classes": ["crypto"]}},
        {"universe": {"tickers": ["AAPL.US"]}},
        {"exit_when_entry_false": True},
        {"exit": BASE["entry"]["conditions"][0]},
        {"rank": {"by": "slow"}},
        {"rank": {"by": "fast", "order": "asc"}},
        {"sizing": {"max_positions": 4}},
        {"sizing": {"top_k": 1}},
        {"sizing": {"allocation": 0.5}},
        {"risk": {"stop_loss_pct": 0.1}},
        {"risk": {"take_profit_pct": 0.1}},
        {"risk": {"trailing_stop_atr_multiple": 3}},
        {"risk": {"trailing_stop_vol_multiple": 0.5}},
        {"entry": BASE["entry"]["conditions"][0]},
        {"entry": {"type": "any", "conditions": BASE["entry"]["conditions"]}},
        {"entry": {"type": "not", "condition": BASE["entry"]}},
        {"indicators": [{"id": "fast", "kind": "sma", "period": 6}, *BASE["indicators"][1:]]},
    ],
)
def test_every_other_setting_changes_it(fields):
    assert meaning_hash(_changed(**fields)) != meaning_hash(BASE)


def test_a_trailing_period_counts_once_there_is_a_trailing_stop():
    one, two = (
        _changed(risk={"trailing_stop_atr_multiple": 3, "trailing_stop_period": p})
        for p in (20, 30)
    )
    assert meaning_hash(one) != meaning_hash(two)


def test_every_field_of_the_spec_is_accounted_for():
    """A new field needs a decision here: does it change what is traded?"""
    for name, fields in FIELDS.items():
        assert set(getattr(spec, name).model_fields) == set(fields), name


def test_the_hash_is_stable():
    """Stored hashes must keep matching: change the form only with a
    migration of ``flow_lineage_meanings``."""
    assert meaning_hash(BASE) == "0ad4d5af1c72f2054f37ac1b1f888437"


def test_the_rule_is_found_through_a_wrapper():
    bare = rule_inside(RuleStrategy.bind(BASE))
    assert bare is not None and (bare.meaning, bare.wrapped) == (meaning_hash(BASE), "")
    params = {"inner_class_path": RULE_STRATEGY_CLASS_PATH, "inner_params": {"spec": BASE}}
    by_class = rule_inside(TrailingStopWrapper, params)
    built = rule_inside(TrailingStopWrapper(params))
    assert by_class is not None and by_class == built
    assert by_class.meaning == bare.meaning and by_class.wrapped
    assert rule_inside(RuleStrategy, {"spec": BASE}) == bare
    assert rule_inside(TrailingStopWrapper) is None  # its default inner is a class strategy


def test_shipped_templates_are_known():
    assert meaning_hash(TEMPLATES["sma_trend_following"].spec) in shipped_meanings()
    assert meaning_hash(BASE) not in shipped_meanings()
