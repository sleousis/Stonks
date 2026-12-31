"""A range the lab may try, marked on a block (REQ-STRAT-STUDIO-20)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stonks.strategies.flow import FlowDocument, FlowState, check, diff, meaning_of, open_rules
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.spec import RuleSpec, validate_spec
from tests.unit.flow.kit import DIP_RULES, TODAY, block, dip, edit, rule_specs, state


def _try(block_id: str, field: str, low: float | None = None, high: float | None = None):
    return {"op": "set_try", "id": block_id, "field": field, "low": low, "high": high}


def _doc(applied: Any) -> dict[str, Any]:
    return applied.state.document.as_json()


def _codes(applied: Any) -> list[str]:
    return [p.code for p in applied.check.problems]


def _tried(applied: Any) -> dict[str, tuple[float, float]]:
    assert applied.check.rules is not None, _codes(applied)
    return {t.path: (t.low, t.high) for t in applied.check.rules.tunables}


def test_ranges_on_blocks_are_what_the_lab_tunes():
    after = edit(
        state(),
        _try("rsi", "period", 7, 21),
        _try("buy", "all[0]", 20, 35),
        _try("hold", "stop_loss", 0.04, 0.12),
    )
    assert _codes(after) == []
    assert _tried(after) == {
        "indicators[0].period": (7, 21),
        "entry.conditions[0].right.value": (20, 35),
        "risk.stop_loss_pct": (0.04, 0.12),
    }
    assert block(_doc(after), "rsi")["try"] == {"period": [7, 21]}
    spec = after.check.rules.model_dump(mode="json")
    tuned = RuleStrategy({"spec": spec, "tune_indicators_0_period": 10}).params["spec"]
    assert tuned["indicators"][0]["period"] == 10


def test_a_range_goes_away_when_asked():
    after = edit(edit(state(), _try("rsi", "period", 7, 21)).state, _try("rsi", "period"))
    assert _doc(after) == dip()


def test_half_a_range_is_no_edit():
    with pytest.raises(ValueError):
        edit(state(), _try("rsi", "period", 7))


def test_a_number_on_the_left_and_inside_a_not():
    row = {"all": [{"not": [30, ">", "a"]}, {"any": [["b", ">", "c"], ["a", "<", 20]]}]}
    after = edit(
        state(),
        {"op": "set_fields", "id": "buy", "set": row},
        _try("buy", "all[0]", 25, 40),
        _try("buy", "all[1][1]", 10, 25),
    )
    assert _tried(after) == {
        "entry.conditions[0].condition.left.value": (25, 40),
        "entry.conditions[1].conditions[1].right.value": (10, 25),
    }


@pytest.mark.parametrize(
    ("edits", "code"),
    [
        ([_try("rsi", "period", 21, 7)], "empty_range"),
        ([_try("rsi", "period", 7.5, 21)], "range_not_whole"),
        ([_try("rsi", "period", 20, 40)], "value_outside_range"),
        ([_try("rsi", "period", 0, 40)], "range_too_wide"),
        ([_try("buy", "all[1]", 1, 2)], "nothing_to_try"),
        ([_try("buy", "all[7]", 1, 2)], "nothing_to_try"),
        ([_try("hold", "take_profit", 0.1, 0.2)], "nothing_to_try"),
        ([_try("hold", "most", 2, 8)], "nothing_to_try"),
        (
            [{"op": "connect", "to": "hold", "input": "sell", "from": "buy"}]
            + [_try("buy", "all[0]", 20, 35)],
            "range_in_two_rules",
        ),
    ],
)
def test_a_range_that_cannot_be_tried_is_named(edits: list[dict[str, Any]], code: str):
    after = edit(state(), *edits)
    assert [p.code for p in after.check.problems if p.weight == "unfinished"] == [code]
    assert not after.check.ready


def test_the_fix_of_a_value_outside_makes_the_range_hold_it():
    after = edit(state(), _try("rsi", "period", 20, 40))
    fixed = edit(after.state, *after.check.problems[0].fix.edits)
    assert _tried(fixed) == {"indicators[0].period": (14, 40)}


def test_the_lab_tries_at_most_three_values():
    three = [
        _try("rsi", "period", 7, 21),
        _try("avg", "period", 40, 60),
        _try("sell", "all[0]", 50, 70),
    ]
    assert edit(state(), *three).check.ready
    four = edit(state(), *three, _try("hold", "stop_loss", 0.04, 0.12))
    assert _codes(four) == ["too_many_ranges"]


def test_a_range_on_an_unused_block_stops_nothing():
    spare = {"id": "spare", "kind": "measure.ema", "in": {"prices": "names"}}
    after = edit(state(), {"op": "add_block", "block": spare}, _try("spare", "period", 30, 60))
    assert after.check.ready and _tried(after) == {}


def test_a_range_follows_its_condition():
    start = edit(state(), _try("buy", "all[0]", 20, 35)).state
    first = {"all": [["b", ">", 5], ["a", "<", 30], ["b", ">", "c"]]}
    after = edit(start, {"op": "set_fields", "id": "buy", "set": first})
    assert block(_doc(after), "buy")["try"] == {"all[1]": [20, 35]}
    changed = edit(start, {"op": "set_fields", "id": "buy", "set": {"all": [["a", "<", 25]]}})
    assert "try" not in block(_doc(changed), "buy")
    other = {"all": [["a", "<", 25], ["b", ">", "c"]]}
    kept = edit(start, {"op": "set_fields", "id": "buy", "set": other})
    assert block(_doc(kept), "buy")["try"] == {"all[0]": [20, 35]}


def test_a_range_goes_with_a_stop_that_is_switched_off_and_undo_brings_it_back():
    start = edit(state(), _try("hold", "stop_loss", 0.04, 0.12)).state
    after = edit(start, {"op": "set_fields", "id": "hold", "set": {"stop_loss": None}})
    assert "try" not in block(_doc(after), "hold") and after.check.ready
    assert edit(after.state, *after.undo).state == start


def test_a_range_is_part_of_what_the_strategy_means():
    plain = meaning_of(state().document)
    ranged = edit(state(), _try("buy", "all[0]", 20, 35)).state.document
    assert meaning_of(ranged) != plain
    turned = ranged.as_json()
    rule = block(turned, "buy")
    rule["set"]["all"].reverse()
    rule["try"] = {"all[1]": [20, 35]}
    assert meaning_of(FlowDocument.model_validate(turned)) == meaning_of(ranged)


# ---- version 1 rules -----------------------------------------------------------------


@st.composite
def _ranged_specs(draw: st.DrawFn) -> RuleSpec:
    """Rules with up to three values to try. Nothing tries the length of a
    measure no rule reads: it would spend trials on nothing."""
    spec = draw(rule_specs()).model_dump(mode="json")
    read = json.dumps([spec["entry"], spec["exit"]]) + f'"id": "{spec["rank"]["by"]}"'
    found: list[tuple[str, float]] = []
    for i, ind in enumerate(spec["indicators"]):
        if ind.get("period", 1000) < 1000 and f'"id": "{ind["id"]}"' in read:
            found.append((f"indicators[{i}].period", ind["period"]))

    def walk(rule: Any, path: str) -> None:
        for name in ("left", "right"):
            if rule.get(name, {}).get("type") == "constant":
                found.append((f"{path}.{name}.value", rule[name]["value"]))
        if rule["type"] == "not":
            walk(rule["condition"], f"{path}.condition")
        for i, child in enumerate(rule.get("conditions", [])):
            walk(child, f"{path}.conditions[{i}]")

    walk(spec["entry"], "entry")
    if spec["exit"] is not None:
        walk(spec["exit"], "exit")
    period = spec["risk"]["trailing_stop_period"]
    if period < 1000:
        found.append(("risk.trailing_stop_period", period))
    chosen = draw(st.lists(st.sampled_from(range(len(found) or 1)), unique=True, max_size=3))
    return (
        validate_spec(
            spec
            | {
                "tunables": [
                    {"path": found[i][0], "low": found[i][1], "high": found[i][1] + 1}
                    for i in sorted(chosen)
                    if found
                ]
            }
        )
        if found
        else validate_spec(spec)
    )


@settings(max_examples=100, deadline=None)
@given(_ranged_specs())
def test_rules_with_ranges_survive_the_round_trip(spec: RuleSpec):
    opened = open_rules(spec.model_dump(mode="json"))
    assert opened.left_out == ()
    result = check(json.loads(json.dumps(opened.document.as_json())))
    assert result.rules is not None, [p.message.en for p in result.problems]
    assert sorted(result.rules.tunables, key=str) == sorted(spec.tunables, key=str)
    without = {"tunables"}
    assert result.rules.model_dump(exclude=without) == spec.model_dump(exclude=without)


@settings(max_examples=60, deadline=None)
@given(_ranged_specs(), _ranged_specs())
def test_undo_brings_the_ranges_back(a: RuleSpec, b: RuleSpec):
    one = FlowState(open_rules(a.model_dump(mode="json"), made_on=TODAY).document)
    two = FlowState(open_rules(b.model_dump(mode="json"), made_on=TODAY).document)
    there = edit(one, *diff(one, two))
    assert there.state.document == two.document
    assert edit(there.state, *there.undo).state.document == one.document


def test_a_range_no_block_can_hold_is_named():
    for path in ("indicators[2].period", "nonsense", 7):
        spec = DIP_RULES | {"tunables": [{"path": path, "low": 1, "high": 2}]}
        assert "tunables" in open_rules(spec).left_out
