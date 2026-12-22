"""What the server says about a wrong document (REQ-FLOW-DOC-3, -5,
REQ-FLOW-WIRE-1, -2, REQ-FLOW-LIMIT-1)."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

import pytest

from stonks.strategies.flow import Problem, apply_edits, block_registry, check
from stonks.strategies.flow.edits import parse_edits
from stonks.strategies.flow.types import FLOW_TYPES
from tests.unit.flow.kit import TODAY, block, dip, state

Change = Callable[[dict[str, Any]], Any]


def _set(block_id: str, **values: Any) -> Change:
    return lambda d: block(d, block_id).setdefault("set", {}).update(values)


def _in(block_id: str, **values: str) -> Change:
    return lambda d: block(d, block_id).setdefault("in", {}).update(values)


def _without(block_id: str, part: str, name: str) -> Change:
    return lambda d: block(d, block_id)[part].pop(name)


def _add(**new: Any) -> Change:
    return lambda d: d["blocks"].append({"v": 1, **new})


def _deep(levels: int) -> Any:
    row: Any = ["a", "<", 30]
    for _ in range(levels):
        row = {"not": row}
    return row


R, U = "refused", "unfinished"
BAD = "bad_setting"

#: name: (change to a good document, code, blocks, field, weight)
BROKEN: dict[str, tuple[Change, str, tuple[str, ...], str, str]] = {
    "loop": (_in("rsi", prices="hold"), "loop", ("rsi", "buy", "sell", "hold"), "in", R),
    "feeds_itself": (_in("sell", b="sell"), "loop", ("sell",), "in", R),
    "duplicate_id": (_add(id="avg", kind="measure.close"), "duplicate_id", ("avg",), "id", R),
    "missing_target": (_in("size", picks="gone"), "missing_block", ("size",), "in.picks", R),
    "two_holdings": (
        _add(id="out2", kind="targets"),
        "several_holdings",
        ("out", "out2"),
        "kind",
        R,
    ),
    "unknown_kind": (_add(id="x", kind="measure.magic"), "unknown_kind", ("x",), "kind", R),
    "unknown_version": (
        lambda d: block(d, "rsi").update(v=7),
        "unknown_version",
        ("rsi",),
        "v",
        R,
    ),
    "unknown_setting": (_set("rsi", colour=1), "unknown_setting", ("rsi",), "colour", R),
    "unknown_input": (_in("rsi", extra="names"), "unknown_input", ("rsi",), "in.extra", R),
    "number_into_yes_no": (_in("hold", buy="avg"), "does_not_fit", ("hold", "avg"), "in.buy", R),
    "names_into_number": (_in("buy", a="names"), "does_not_fit", ("buy", "names"), "in.a", R),
    "nothing_to_connect": (_in("buy", a="out"), "does_not_fit", ("buy", "out"), "in.a", R),
    "bad_interval": (
        lambda d: d.update(decides={"interval": "soon"}),
        "bad_interval",
        (),
        "decides.interval",
        R,
    ),
    "unknown_part": (lambda d: d.update(code="x"), "bad_shape", (), "code", R),
    "unknown_part_of_a_block": (
        lambda d: block(d, "rsi").update(eval="x"),
        "bad_shape",
        ("rsi",),
        "eval",
        R,
    ),
    "another_format": (lambda d: d.update(format="x"), "bad_shape", (), "format", R),
    "bad_id": (lambda d: block(d, "rsi").update(id="a b"), "bad_shape", ("a b",), "id", R),
    "long_name": (lambda d: d.update(name="x" * 101), "bad_shape", (), "name", R),
    "blocks_not_a_list": (lambda d: d.update(blocks={}), "bad_shape", (), "blocks", R),
    "block_not_an_object": (lambda d: d["blocks"].append(7), "bad_shape", ("#10",), "blocks", R),
    "nested_too_deep": (_set("sell", all=[_deep(16)]), BAD, ("sell",), "all", R),
    "group_too_wide": (_set("sell", all=[["a", ">", 1]] * 33), BAD, ("sell",), "all", R),
    "too_many_parts": (
        _set("sell", all=[{"any": [["a", ">", 1]] * 32}] * 8),
        BAD,
        ("sell",),
        "all",
        R,
    ),
    "two_groups": (_set("sell", any=[["a", ">", 1]]), BAD, ("sell",), "any", R),
    "length_too_small": (_set("rsi", period=1), BAD, ("rsi",), "period", U),
    "length_too_large": (_set("avg", period=1001), BAD, ("avg",), "period", U),
    "length_is_text": (_set("avg", period="x"), BAD, ("avg",), "period", U),
    "stop_out_of_range": (_set("hold", stop_loss=1.0), BAD, ("hold",), "stop_loss", U),
    "stop_is_text": (_set("hold", stop_loss="8%"), BAD, ("hold",), "stop_loss", U),
    "unknown_choice": (_set("hold", prefer="best"), BAD, ("hold",), "prefer", U),
    "no_kinds": (_set("names", asset_classes=[]), BAD, ("names",), "asset_classes", U),
    "no_typed_names": (
        lambda d: block(d, "names").update(kind="names.typed"),
        BAD,
        ("names",),
        "tickers",
        U,
    ),
    "no_condition": (_without("sell", "set", "all"), BAD, ("sell",), "all", U),
    "empty_group": (_set("sell", all=[{"any": []}]), BAD, ("sell",), "all[0]", U),
    "unreadable_row": (_set("sell", all=[["a", "=>", 3]]), BAD, ("sell",), "all[0]", U),
    "two_fixed_numbers": (_set("sell", all=[[1, "<", 2]]), BAD, ("sell",), "all[0]", U),
    "row_reads_nothing": (_without("sell", "in", "a"), BAD, ("sell",), "all[0]", U),
    "no_holdings": (
        lambda d: d["blocks"].remove(block(d, "out")),
        "no_holdings",
        (),
        "blocks",
        U,
    ),
    "no_buy_rule": (_without("hold", "in", "buy"), "not_connected", ("hold",), "in.buy", U),
    "no_ranking": (_without("hold", "in", "rank"), "not_connected", ("hold",), "in.rank", U),
    "no_prices": (_without("avg", "in", "prices"), "not_connected", ("avg",), "in.prices", U),
}


def _sentences(text: str) -> int:
    """Marks that end a sentence, outside quotes and examples."""
    bare = re.sub(r"“.*?”|«.*?»|\[.*?\]", "x", text)
    return len(re.findall(r"[.;?](?=\s|$)", bare))


def _plain(p: Problem) -> None:
    """A reason is one sentence, or the two of a connection that does not
    fit, and the fix is one, in both languages."""
    most = 2 if p.code == "does_not_fit" else 1
    for text in p.message.texts():
        assert 1 <= _sentences(text) <= most, text
        assert "{" not in text
    for text in p.fix.text.texts():
        assert _sentences(text) == 1, text
    assert re.search("[α-ω]", p.message.el) and re.search("[α-ω]", p.fix.text.el)


def test_the_set_of_broken_documents_is_large_enough():
    assert len(BROKEN) >= 20
    assert check(dip()).problems == ()


@pytest.mark.parametrize("name", BROKEN)
def test_a_broken_document_names_the_block_the_field_and_one_fix(name: str):
    change, code, blocks, field, weight = BROKEN[name]
    doc = dip()
    change(doc)
    result = check(json.loads(json.dumps(doc)))
    assert not result.ready
    found = [p for p in result.problems if p.code == code and p.blocks == blocks]
    assert [(p.field, p.weight) for p in found] == [(field, weight)], [
        (p.code, p.blocks, p.field, p.weight) for p in result.problems
    ]
    for p in result.problems:
        _plain(p)


def test_all_problems_come_back_in_one_answer():
    doc = dip()
    for name in ("duplicate_id", "missing_target", "two_holdings", "number_into_yes_no"):
        BROKEN[name][0](doc)
    _set("rsi", period=1)(doc)
    _set("hold", most=0, stop_loss=5)(doc)
    codes = {(p.code, p.field) for p in check(doc).problems}
    assert {c for c, _ in codes} == {
        "duplicate_id",
        "missing_block",
        "several_holdings",
        "does_not_fit",
        BAD,
    }
    assert {(BAD, f) for f in ("period", "most", "stop_loss")} <= codes


@pytest.mark.parametrize("raw", [None, 3, [], "x", {"blocks": None}, {"blocks": [None]}])
def test_anything_else_is_refused_without_an_error(raw: Any):
    result = check(raw)
    assert result.document is None and result.refused


# ---- fixes that work ----------------------------------------------------------------


@pytest.mark.parametrize("name", [n for n, b in BROKEN.items() if b[4] == U])
def test_a_fix_with_edits_repairs_the_problem(name: str):
    change, code, blocks, field, _ = BROKEN[name]
    doc = dip()
    change(doc)
    problem = next(p for p in check(doc).problems if (p.code, p.field) == (code, field))
    if problem.fix.edits:
        after = apply_edits(state(doc), parse_edits(problem.fix.edits), today=TODAY).check
        assert (code, blocks, field) not in [(p.code, p.blocks, p.field) for p in after.problems]


def test_an_empty_strategy_can_be_built_from_the_offered_fixes_alone():
    """Every step is on offer. What is left at the end is the condition."""
    start = state({"blocks": []})
    for _ in range(20):
        problems = [p for p in check(start.document.as_json()).problems if p.fix.edits]
        if not problems:
            break
        start = apply_edits(start, parse_edits(problems[0].fix.edits), today=TODAY).state
    left = check(start.document.as_json()).problems
    assert [(p.code, p.field) for p in left if p.weight == U] == [(BAD, "all")]


# ---- connections ---------------------------------------------------------------------


def test_the_sentence_of_the_design_document():
    doc = dip()
    _in("hold", buy="avg")(doc)
    found = next(p for p in check(doc).problems if p.code == "does_not_fit")
    assert found.message.en == "The average price is a number. Buy needs a yes or no."
    assert found.fix.text.en == "Add a comparison?"
    assert found.message.el == "Η μέση τιμή είναι αριθμός. Η αγορά χρειάζεται ένα ναι ή όχι."


def test_the_offered_block_goes_between():
    doc = dip()
    _in("hold", buy="rsi")(doc)
    fix = next(p for p in check(doc).problems if p.code == "does_not_fit").fix
    after = apply_edits(state(), parse_edits(fix.edits), today=TODAY)
    assert after.check.ready
    hold, when = after.state.document.block("hold"), after.state.document.block("when")
    assert hold is not None and when is not None
    assert hold.inputs["buy"] == "when"
    assert when.set == {"all": [["rsi", "<", 30.0]]}


def test_there_are_seven_types_and_only_a_fitting_one_connects():
    assert len(FLOW_TYPES) == 7
    registry = block_registry()
    for source in registry.values():
        for target in registry.values():
            named = target.input("a") if target.named_inputs else None
            for entry in (*target.inputs, *([named] if named else [])):
                doc = {
                    "blocks": [
                        {"id": "s", "kind": source.kind},
                        {"id": "t", "kind": target.kind, "in": {entry.name: "s"}},
                    ]
                }
                refused = [p for p in check(doc).refused if p.code == "does_not_fit"]
                assert bool(refused) == (entry.takes not in source.outputs)
                for p in refused:
                    _plain(p)


# ---- size -----------------------------------------------------------------------------


def _measures(n: int) -> dict[str, Any]:
    doc = dip()
    doc["blocks"] += [
        {"id": f"x{i}", "kind": "measure.close", "v": 1} for i in range(n - len(doc["blocks"]))
    ]
    return doc


def test_one_hundred_blocks_fit_and_one_more_is_refused():
    assert check(_measures(100)).ready
    result = check(_measures(101))
    assert result.document is None and [p.code for p in result.refused] == ["too_many_blocks"]


def test_250_connections_fit_and_one_more_is_refused():
    doc = dip()
    have = sum(len(b.get("in", {})) for b in doc["blocks"])
    block(doc, "buy")["in"] |= {f"x{i}": "rsi" for i in range(250 - have)}
    assert check(doc).ready
    block(doc, "buy")["in"]["more"] = "rsi"
    assert [p.code for p in check(doc).refused] == ["too_many_connections"]


def test_a_document_over_512_kb_is_refused():
    doc = dip()
    block(doc, "names").update(kind="names.typed", set={"tickers": ["ΑΑΑΑΑΑΑ.AT"] * 40_000})
    assert [p.code for p in check(doc).refused] == ["too_large"]


def test_a_hostile_document_is_refused_before_it_is_read(monkeypatch):
    """Size comes first: nothing is parsed, and deep nesting costs no stack."""
    deep: Any = []
    for _ in range(100_000):
        deep = [deep]

    def never(*_a: Any, **_k: Any) -> None:
        raise AssertionError("the document was read")

    monkeypatch.setattr("stonks.strategies.flow.checking.FlowDocument.model_validate", never)
    started = time.perf_counter()
    for doc, code in (
        ({"blocks": [{"id": "a", "kind": "decide.when", "set": {"all": deep}}]}, "too_deep"),
        ({"blocks": [{"id": "a", "kind": "targets"}] * 200_000}, "too_large"),
        ({"blocks": [{}] * 101}, "too_many_blocks"),
    ):
        result = check(doc)
        assert code in [p.code for p in result.refused]
        _plain(result.refused[0])
    assert time.perf_counter() - started < 10
    while deep:  # unwrap by hand: freeing it in one go recurses in C
        deep = deep.pop()
