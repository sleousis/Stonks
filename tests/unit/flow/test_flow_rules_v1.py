"""Version 1 rules open as blocks and compile back unchanged
(REQ-FLOW-DOC-7, REQ-FLOW-MIG-1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stonks.features.forecasters import forecaster_names
from stonks.strategies.flow import FlowDocument, block_registry, check, open_rules
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules import INDICATOR_KINDS, TEMPLATES, validate_spec
from stonks.strategies.rules.spec import RiskExits, RuleSpec, Sizing
from tests.unit.flow.kit import DIP, DIP_RULES, block, dip, rule_specs

GOLDEN = [
    json.loads(line)
    for line in (Path(__file__).parent / "golden_specs.jsonl").read_text("utf-8").splitlines()
]


def test_the_golden_set_covers_every_part_of_version_1():
    specs = [validate_spec(g["spec"]) for g in GOLDEN]
    assert len(specs) >= 50
    assert {i.kind for s in specs for i in s.indicators} == set(INDICATOR_KINDS)
    for model, part in ((Sizing, "sizing"), (RiskExits, "risk"), (RuleSpec, None)):
        default = {
            k: f.get_default(call_default_factory=True) for k, f in model.model_fields.items()
        }
        for name in model.model_fields:
            used = {repr(getattr(getattr(s, part) if part else s, name)) for s in specs} - {
                repr(default[name])
            }
            # Blocks hold no tunables: opening names them in left_out
            # (tests/unit/flow/test_flow_market_filter.py).
            # The record of blocks is written when a strategy runs, never by the rules.
            assert used or name in ("version", "tunables", "blocks", "off"), (
                f"no golden spec changes {part}.{name}"
            )
    text = json.dumps([g["spec"] for g in GOLDEN])
    assert all(f'"{op}"' in text for op in ("<", "<=", ">", ">=", "crosses_above", "crosses_below"))


@pytest.mark.parametrize("golden", GOLDEN, ids=[g["id"] for g in GOLDEN])
def test_a_golden_spec_opens_as_blocks_and_compiles_back_equal(golden: dict[str, Any]):
    spec = validate_spec(golden["spec"])
    opened = open_rules(golden["spec"])
    assert opened.left_out == ()
    result = check(opened.document.as_json())
    assert result.rules == spec, [p.message.en for p in result.problems]
    # The same spec in the same class: the same strategy, so the same orders.
    assert RuleStrategy({"spec": result.rules.model_dump(mode="json")}).params == (
        RuleStrategy({"spec": golden["spec"]}).params
    )


@pytest.mark.parametrize("golden", GOLDEN, ids=[g["id"] for g in GOLDEN])
def test_a_stored_document_keeps_its_rules(golden: dict[str, Any]):
    """The document as it was stored when the blocks were first built. A
    change to a block that would change a saved strategy fails here."""
    assert check(golden["flow"]).rules == validate_spec(golden["spec"])
    assert open_rules(golden["spec"]).document.as_json() == golden["flow"]


@settings(max_examples=150, deadline=None)
@given(rule_specs())
def test_any_version_1_spec_survives_the_round_trip(spec: RuleSpec):
    opened = open_rules(spec.model_dump(mode="json"))
    stored = json.loads(json.dumps(opened.document.as_json()))
    assert check(stored).rules == spec


@pytest.mark.parametrize("template", TEMPLATES.values(), ids=list(TEMPLATES))
def test_every_template_opens_ready_to_test(template):
    result = check(open_rules(template.spec).document.as_json())
    assert result.ready and result.problems == ()


def test_the_design_document_compiles():
    rules = check(DIP).rules
    assert rules is not None
    assert [i.id for i in rules.indicators] == ["rsi", "avg", "close"]
    assert rules.rank.by == "rsi" and rules.rank.order == "asc"
    assert rules.risk.stop_loss_pct == 0.08 and rules.sizing.max_positions == 5
    assert rules.universe.tickers is None
    RuleStrategy({"spec": rules.model_dump(mode="json")})


def test_there_is_a_block_for_every_indicator():
    kinds = {k.removeprefix("measure.") for k in block_registry() if k.startswith("measure.")}
    assert kinds == set(INDICATOR_KINDS)


def test_block_bounds_are_the_version_1_bounds():
    """Bounds are written in the block modules, so this holds them equal."""
    defs = RuleSpec.model_json_schema()["$defs"]
    v1 = {
        kind: d["properties"]
        for name, d in defs.items()
        if name.endswith("Indicator")
        for kind in (d["properties"]["kind"].get("enum") or [d["properties"]["kind"]["const"]])
    }
    bounds = ("minimum", "maximum", "enum", "type")
    for kind, known in v1.items():
        ours = (
            block_registry()[f"measure.{kind}"].Settings.model_json_schema().get("properties", {})
        )
        # A score reads its number through a connection, and a formula can come
        # from the factor library by name.
        theirs = {k: v for k, v in known.items() if k not in ("id", "kind", "of")}
        assert set(ours) - {"factor"} == set(theirs), kind
        if kind == "forecast":  # the models come from their own registry
            theirs.pop("model")
            assert set(ours["model"]["enum"]) == set(forecaster_names())
        if kind == "score":  # only a pair makes the gap between two names
            theirs["how"] = {**theirs["how"], "enum": ["place", "distance"]}
        for name, prop in theirs.items():
            if name != "expression":  # empty while a person writes it
                assert {b: prop.get(b) for b in bounds} == {b: ours[name].get(b) for b in bounds}


# ---- unfinished drafts ----------------------------------------------------------

SPEC = DIP_RULES


def test_an_empty_draft_opens_as_an_empty_strategy():
    opened = open_rules({})
    assert opened.document.blocks == [] and opened.left_out == ()


def test_an_unfinished_draft_opens_with_what_can_be_read():
    raw = {
        **SPEC,
        "interval": "soon",
        "indicators": [
            {"id": "rsi14", "kind": "rsi", "period": 0},
            {"id": "rsi14", "kind": "rsi"},
            {"id": "x", "kind": "magic"},
            "oops",
        ],
        "rank": {"by": "gone"},
        "exit": {"type": "compare"},
        "surprise": 1,
    }
    opened = open_rules(raw)
    assert set(opened.left_out) == {
        "interval",
        "surprise",
        "indicators[1]",
        "indicators[2]",
        "indicators[3]",
        "exit",
        "rank.by",
    }
    result = check(opened.document.as_json())
    assert not result.refused and not result.ready
    assert {(p.blocks[0], p.field) for p in result.problems if p.weight == "unfinished"} == {
        ("rsi14", "period"),
        ("buy", "all[1]"),
        ("buy", "all[1]"),
        ("sell", "all"),
        ("hold", "in.rank"),
    }


_JUNK = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=5),
    lambda x: st.lists(x, max_size=3) | st.dictionaries(st.text(max_size=5), x, max_size=3),
    max_leaves=6,
)


@settings(max_examples=200, deadline=None)
@given(spec=rule_specs(), junk=_JUNK, data=st.data())
def test_any_broken_draft_still_opens_and_can_be_saved(spec: RuleSpec, junk: Any, data):
    """Every draft opens (REQ-FLOW-MIG-1), and what opens is never refused."""
    raw = spec.model_dump(mode="json")
    path = data.draw(st.sampled_from(sorted(raw)))
    inner = raw[path]
    if isinstance(inner, dict) and data.draw(st.booleans()):
        inner[data.draw(st.sampled_from(sorted(inner)))] = junk
    elif isinstance(inner, list) and inner:
        inner[0] = junk
    else:
        raw[path] = junk
    opened = open_rules(raw)
    result = check(json.loads(json.dumps(opened.document.as_json(), allow_nan=False)))
    assert result.refused == []


def test_the_ids_a_person_gave_are_kept():
    roles = {"names": "mylist", "buy": "enter", "out": "end"}
    ids = [b.id for b in open_rules(SPEC, roles=roles).document.blocks]
    assert ids == ["mylist", "rsi14", "sma50", "close", "enter", "sell", "hold", "size", "end"]


def test_an_indicator_called_like_a_block_keeps_its_id():
    raw = json.loads(
        json.dumps(SPEC)
        .replace('"close", "kind"', '"buy", "kind"')
        .replace('"id": "close"', '"id": "buy"')
    )
    opened = open_rules(raw)
    assert check(opened.document.as_json()).rules == validate_spec(raw)
    assert {b.id for b in opened.document.blocks} >= {"buy", "buy_2"}


# ---- what version 1 cannot run -----------------------------------------------------


def _refusal(doc: dict[str, Any], code: str):
    result = check(doc)
    assert not result.ready
    return next(p for p in result.problems if p.code == code)


def test_a_measure_on_another_list_is_named():
    doc = dip()
    doc["blocks"].append({"id": "other", "kind": "names.daily_run", "v": 1})
    block(doc, "avg")["in"] = {"prices": "other"}
    assert _refusal(doc, "another_list").blocks == ("avg",)


def test_the_measure_over_the_limit_is_named():
    doc = dip()
    ids = [f"m{i}" for i in range(33)]
    doc["blocks"] += [
        {"id": i, "kind": "measure.sma", "v": 1, "in": {"prices": "names"}} for i in ids
    ]
    half = 17
    for target, part in (("buy", ids[:half]), ("sell", ids[half:])):
        block(doc, target)["in"] |= {i: i for i in part}
        block(doc, target)["set"]["all"] += [[i, ">", 0] for i in part]
    over = [p for p in check(doc).problems if p.code == "too_many_measures"]
    assert [p.blocks for p in over] == [("m29",), ("m30",), ("m31",), ("m32",)]


def test_a_company_figure_without_stocks_is_named_with_a_fix():
    doc = dip()
    block(doc, "names")["set"] = {"asset_classes": ["crypto"]}
    block(doc, "avg")["kind"] = "measure.roe"
    del block(doc, "avg")["set"]
    found = _refusal(doc, "only_stocks")
    assert found.blocks == ("avg",)
    assert found.fix.edits[0]["set"] == {"asset_classes": ["crypto", "equity"]}


def test_a_block_that_changes_nothing_does_not_stop_a_test():
    doc = dip()
    doc["blocks"] += [
        {"id": "spare", "kind": "measure.atr", "v": 1, "in": {"prices": "names"}},
        {"id": "half", "kind": "measure.rsi", "v": 1, "set": {"period": 0}},
        {"id": "idea", "kind": "decide.when", "v": 1},
    ]
    result = check(doc)
    assert result.rules is not None
    assert [i.id for i in result.rules.indicators] == ["rsi", "avg", "close", "spare"]
    assert set(result.unused) == {"spare", "half", "idea"}
    assert set(result.left_out) == {"half", "idea"}
    assert {p.weight for p in result.problems} == {"warning"}


def test_a_block_outside_version_1_is_refused_by_name(monkeypatch):
    block_class = type(block_registry()["measure.sma"])
    monkeypatch.setattr(block_class, "indicator", lambda self, settings: None)
    found = _refusal(dip(), "cannot_run_yet")
    assert found.blocks == ("avg",)
    monkeypatch.setattr(
        block_class, "indicator", lambda self, settings: {"kind": "sma", "period": 5000}
    )
    assert _refusal(dip(), "too_far_back").blocks == ("avg",)


def test_the_document_model_reads_back_what_it_writes():
    document = FlowDocument.model_validate(DIP)
    assert document.as_json() == DIP
