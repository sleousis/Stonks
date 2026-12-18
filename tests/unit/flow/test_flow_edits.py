"""Typed edits, all or none, with their undo (REQ-FLOW-API-3), and what
never changes a strategy's meaning (REQ-FLOW-DOC-4)."""

from __future__ import annotations

import copy
import random
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from stonks.strategies.flow import (
    Applied,
    FlowDocument,
    FlowRefused,
    FlowState,
    check,
    diff,
    meaning_of,
    open_rules,
)
from stonks.strategies.flow.edits import MAX_EDITS, parse_edits
from tests.unit.flow.kit import DIP, TODAY, block, dip, edit, rule_specs, state


def _doc(result: Applied) -> dict[str, Any]:
    return result.state.document.as_json()


def test_each_edit_does_one_thing():
    fast = {"id": "fast", "kind": "measure.ema", "in": {"prices": "names"}}
    after = edit(
        state(),
        {"op": "set_text", "name": "Dip", "hypothesis": ""},
        {"op": "set_interval", "interval": "4h"},
        {"op": "set_fields", "id": "rsi", "set": {"period": 7}},
        {"op": "set_fields", "id": "hold", "set": {"stop_loss": None, "take_profit": 0.2}},
        {"op": "add_block", "block": fast},
        {"op": "connect", "to": "hold", "input": "rank", "from": "fast"},
        {"op": "disconnect", "to": "hold", "input": "sell"},
        {"op": "remove_block", "id": "sell"},
        {"op": "set_view", "id": "rsi", "view": {"x": 10, "y": 20.5, "colour": "blue"}},
    )
    doc = _doc(after)
    assert doc["name"] == "Dip" and "hypothesis" not in doc
    assert doc["decides"] == {"interval": "4h"}
    assert block(doc, "rsi")["set"] == {"period": 7}
    assert block(doc, "hold")["set"] == {"prefer": "low", "most": 5, "take_profit": 0.2}
    assert block(doc, "hold")["in"] == {"names": "names", "buy": "buy", "rank": "fast"}
    assert [b["id"] for b in doc["blocks"]][-1] == "fast"
    assert after.state.view["rsi"].x == 10
    assert after.check.ready


def test_a_removed_block_takes_its_connections_along():
    after = edit(state(), {"op": "remove_block", "id": "avg"})
    assert block(_doc(after), "buy")["in"] == {"a": "rsi", "b": "close"}
    assert [(p.blocks, p.field) for p in after.check.problems if p.weight == "unfinished"] == [
        (("buy",), "all[1]")
    ]


def test_the_server_names_a_block_without_an_id():
    new = {"op": "add_block", "block": {"kind": "measure.rsi"}}
    ids = [b.id for b in edit(state(), new, new).state.document.blocks]
    assert ids[-2:] == ["rsi_2", "rsi_3"]


def test_a_batch_may_pass_through_a_broken_middle():
    moved = copy.deepcopy(block(dip(), "out"))
    after = edit(
        state(),
        {"op": "add_block", "block": {**moved, "id": "end"}},
        {"op": "remove_block", "id": "out"},
    )
    assert after.check.ready


@pytest.mark.parametrize(
    "bad",
    [
        {"op": "remove_block", "id": "gone"},
        {"op": "set_fields", "id": "gone", "set": {"period": 3}},
        {"op": "connect", "to": "hold", "input": "buy", "from": "avg"},
        {"op": "connect", "to": "rsi", "input": "prices", "from": "gone"},
        {"op": "add_block", "block": {"id": "rsi", "kind": "measure.rsi"}},
        {"op": "add_block", "block": {"id": "x", "kind": "no.such"}},
        {"op": "set_view", "id": "gone", "view": {"x": 1}},
        {"op": "set_interval", "interval": "soon"},
    ],
    ids=lambda b: b["op"],
)
def test_one_bad_edit_refuses_all_of_them(bad: dict[str, Any]):
    start = state()
    with pytest.raises(FlowRefused) as refused:
        edit(start, {"op": "set_text", "name": "Changed"}, bad)
    assert refused.value.problems and all(p.weight == "refused" for p in refused.value.problems)
    assert start.document.as_json() == DIP and start.view == {}


def test_every_missing_block_is_named_at_once():
    with pytest.raises(FlowRefused) as refused:
        edit(state(), {"op": "remove_block", "id": "a1"}, {"op": "remove_block", "id": "a2"})
    assert [p.blocks for p in refused.value.problems] == [("a1",), ("a2",)]


def test_a_value_out_of_bounds_is_kept_and_named():
    after = edit(state(), {"op": "set_fields", "id": "rsi", "set": {"period": 0}})
    assert not after.check.ready
    assert block(_doc(after), "rsi")["set"] == {"period": 0}


def test_one_save_has_a_limit():
    with pytest.raises(FlowRefused):
        edit(state(), *[{"op": "set_text", "name": "x"}] * (MAX_EDITS + 1))


@pytest.mark.parametrize(
    "raw",
    [
        {"op": "run", "code": "1"},
        {"op": "remove_block", "id": "a", "force": True},
        {"op": "set_view", "id": "rsi", "view": {"x": float("nan")}},
        {"op": "set_view", "id": "rsi", "view": {"colour": "url(x)"}},
    ],
)
def test_an_unknown_edit_or_part_is_no_edit(raw: dict[str, Any]):
    with pytest.raises(ValidationError):
        parse_edits([raw])


# ---- undo --------------------------------------------------------------------------------


@settings(max_examples=100, deadline=None)
@given(a=rule_specs(), b=rule_specs(), x=st.floats(-1e4, 1e4))
def test_undo_brings_back_the_state_before(a, b, x: float):
    """Between any two strategies, the difference is a list of edits, and
    undoing it gives back the first, layout included."""
    one = FlowState(open_rules(a.model_dump(mode="json"), made_on=TODAY).document)
    one = edit(one, {"op": "set_view", "id": "hold", "view": {"x": x, "collapsed": True}}).state
    two = FlowState(open_rules(b.model_dump(mode="json"), made_on=TODAY).document)
    there = edit(one, *diff(one, two))
    assert there.state == two
    back = edit(there.state, *there.undo)
    assert back.state == one


def test_the_undo_of_a_move_is_a_move():
    after = edit(state(), {"op": "set_view", "id": "rsi", "view": {"x": 1, "y": 2}})
    assert after.undo == [{"op": "set_view", "id": "rsi", "view": None}]


# ---- meaning ------------------------------------------------------------------------------


def _meaning(doc: dict[str, Any]) -> str:
    result = check(doc)
    assert result.document is not None and not result.refused
    return meaning_of(result.document)


@settings(max_examples=100, deadline=None)
@given(spec=rule_specs(), seed=st.integers(0, 2**32), x=st.floats(-1e4, 1e4))
def test_layout_order_names_and_texts_never_change_the_meaning(spec, seed: int, x: float):
    doc = open_rules(spec.model_dump(mode="json")).document.as_json()
    before, rules = _meaning(doc), check(doc).rules
    moved = edit(
        FlowState(FlowDocument.model_validate(doc)),
        *[
            {"op": "set_view", "id": b["id"], "view": {"x": x, "colour": "red", "collapsed": True}}
            for b in doc["blocks"]
        ],
    )
    assert _meaning(_doc(moved)) == before
    assert moved.check.rules == rules

    shuffled = copy.deepcopy(doc)
    random.Random(seed).shuffle(shuffled["blocks"])
    shuffled |= {"name": "Other", "description": "x", "hypothesis": "y"}
    assert _meaning(shuffled) == before
    again = check(shuffled).rules
    assert again is not None and rules is not None
    assert {i.id: i for i in again.indicators} == {i.id: i for i in rules.indicators}
    same = {"entry", "exit", "exit_when_entry_false", "rank", "sizing", "risk", "universe"}
    assert again.model_dump(include=same) == rules.model_dump(include=same)


def test_the_ids_a_person_gave_do_not_count():
    renamed = dip()
    block(renamed, "rsi")["id"] = "fear"
    block(renamed, "buy")["in"] = {"x": "fear", "b": "close", "c": "avg"}
    block(renamed, "buy")["set"] = {"all": [["b", ">", "c"], ["x", "<", 30]]}
    block(renamed, "sell")["in"] = {"a": "fear"}
    block(renamed, "hold")["in"]["rank"] = "fear"
    assert _meaning(renamed) == _meaning(dip())


def test_a_default_written_out_a_spare_block_and_one_row_do_not_count():
    doc = dip()
    block(doc, "hold")["set"] |= {"trail_period": 20, "sell_when_buy_stops": False}
    block(doc, "sell")["set"] = {"is": ["a", ">", 55.0]}
    doc["blocks"].append({"id": "spare", "kind": "measure.atr", "v": 1})
    assert _meaning(doc) == _meaning(dip())


@pytest.mark.parametrize(
    "change",
    [
        lambda d: block(d, "rsi")["set"].update(period=15),
        lambda d: block(d, "buy")["set"]["all"][0].__setitem__(2, 29),
        lambda d: block(d, "buy")["set"]["all"][0].__setitem__(1, "<="),
        lambda d: block(d, "buy")["set"].update(any=block(d, "buy")["set"].pop("all")),
        lambda d: block(d, "hold")["in"].update(rank="avg"),
        lambda d: block(d, "hold")["in"].pop("sell"),
        lambda d: block(d, "hold")["set"].update(prefer="high"),
        lambda d: block(d, "names")["set"].update(asset_classes=["equity", "crypto"]),
        lambda d: d.update(decides={"interval": "1h"}),
        lambda d: block(d, "size").update(set={"share": 0.5}),
    ],
)
def test_a_real_change_changes_the_meaning(change):
    doc = dip()
    change(doc)
    assert _meaning(doc) != _meaning(dip())


def test_rules_typed_again_mean_the_same():
    """Rules opened as blocks mean the same as the blocks they came from."""
    result = check(dip())
    assert result.rules is not None
    spec = result.rules.model_dump(mode="json")
    assert _meaning(open_rules(spec).document.as_json()) == _meaning(dip())
    spec["indicators"].reverse()
    again = open_rules(spec | {"name": "Again"}).document
    assert _meaning(again.as_json()) == _meaning(dip())


# ---- names typed by hand ---------------------------------------------------------------------


def test_stonks_dates_a_typed_list_and_an_edit_cannot():
    """REQ-FLOW-BLOCK-16."""

    def made_on(result: Applied) -> str:
        return block(_doc(result), "mine")["set"]["made_on"]

    typed = {"tickers": ["AAPL.US"], "made_on": "1999-01-01"}
    first = edit(
        state(),
        {"op": "add_block", "block": {"id": "mine", "kind": "names.typed", "set": typed}},
        today="2026-01-05",
    )
    assert made_on(first) == "2026-01-05"
    same = edit(
        first.state,
        {"op": "set_fields", "id": "mine", "set": {"made_on": "1999-01-01"}},
        {"op": "set_text", "name": "x"},
        today="2026-02-01",
    )
    assert made_on(same) == "2026-01-05"
    grown = edit(
        same.state,
        {"op": "set_fields", "id": "mine", "set": {"tickers": ["AAPL.US", "NVDA.US"]}},
        today="2026-03-01",
    )
    assert made_on(grown) == "2026-03-01"
