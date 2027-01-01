"""Versions of a strategy and of its blocks (REQ-FLOW-VER-1, -3, -4): what
changed in words, an old block that keeps its maths, and the offer to move."""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import stonks.strategies.flow.blocks as blocks_package
from stonks.strategies.flow import FlowDocument, block_registry, check, meaning_of
from stonks.strategies.flow.changes import changes
from stonks.strategies.flow.checking import check as full_check
from stonks.strategies.flow.measure import Measure
from stonks.strategies.flow.registry import block_versions, get_block
from stonks.strategies.flow.rules_v1 import nodes_of, open_rules
from stonks.strategies.flow.upgrades import signal_difference, upgrades_of
from stonks.strategies.rules.series import NameBars, measure_series
from stonks.strategies.rules.spec import validate_spec
from tests.unit.flow.kit import DIP, edit, state
from tests.unit.flow.test_flow_blocks import check_words

#: The same settings, another answer: version 1 looked back twice as far.
MODULE = """
from pydantic import Field
from stonks.strategies.flow.base import BlockSettings, Setting
from stonks.strategies.flow.measure import Measure
from stonks.strategies.flow.questions import RISING
from stonks.strategies.flow.words import Words


class GapV1(Measure):
    kind = "measure.gap"
    superseded = True
    question = RISING
    name = Words("Overnight jump", "Νυχτερινό άλμα")
    trade_name = Words("Gap", "Χάσμα τιμής")
    sentence = Words("How far it opened from the last close.", "Πόσο μακριά άνοιξε.")
    subject = Words("The jump", "Το άλμα")

    class Settings(BlockSettings):
        bars: int = Field(default=2, ge=1, le=9)

    settings = {"bars": Setting(Words("Length", "Διάρκεια"), unit="candles")}

    def indicator(self, settings):
        return {"kind": "roc", "period": settings.bars * 2}


class Gap(GapV1):
    version = 2
    superseded = False
    earlier = (GapV1,)
    changed = Words("It counts each candle once.", "Μετρά κάθε κερί μία φορά.")

    class Settings(BlockSettings):
        length: int = Field(default=2, ge=1, le=9)

    settings = {"length": Setting(Words("Length", "Διάρκεια"), unit="candles")}

    def settings_from(self, settings, version):
        return {"length": settings["bars"]} if "bars" in settings else {}

    def indicator(self, settings):
        return {"kind": "roc", "period": settings.length}
"""


@pytest.fixture
def gap(tmp_path, monkeypatch) -> Iterator[str]:
    (tmp_path / "gap.py").write_text(MODULE, encoding="utf-8")
    monkeypatch.setattr(blocks_package, "__path__", [*blocks_package.__path__, str(tmp_path)])
    block_registry.cache_clear()
    yield "measure.gap"
    sys.modules.pop(f"{blocks_package.__name__}.gap", None)
    block_registry.cache_clear()


def _old_document() -> dict:
    doc = copy.deepcopy(DIP)
    doc["blocks"][1] = {
        "id": "rsi",
        "kind": "measure.gap",
        "v": 1,
        "set": {"bars": 3},
        "in": {"prices": "names"},
    }
    buy = next(b for b in doc["blocks"] if b["id"] == "buy")
    buy["set"]["all"][0][2] = 0  # it bought after any fall
    return doc


def _bars(ticker: str, seed: int, n: int = 400) -> NameBars:
    walk = np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.02, n))) * 100
    frame = pd.DataFrame({"timestamp": pd.bdate_range("2024-01-01", periods=n)})
    for column in ("open", "high", "low", "close"):
        frame[column] = walk
    frame["volume"] = 1e6
    return NameBars.of(ticker, frame)


# ---- the versions of a block ----------------------------------------------------


def test_an_old_strategy_keeps_the_version_it_was_built_on(gap: str) -> None:
    old = full_check(_old_document())
    assert old.ready and old.rules is not None
    assert [i.period for i in old.rules.indicators if i.id == "rsi"] == [6]
    assert [b.version for b in block_versions(gap)] == [2, 1]
    # a new one gets the newest, and its settings are its own
    added = edit(state(), {"op": "add_block", "block": {"id": "gap", "kind": gap}})
    assert added.state.document.block("gap").v == 2
    refused = _old_document()
    refused["blocks"][1]["v"] = 3
    assert [p.code for p in check(refused).refused] == ["unknown_version"]


def test_moving_to_the_newest_version_is_offered_and_can_be_undone(gap: str) -> None:
    before = state(_old_document())
    (offer,) = upgrades_of(before.document)
    assert (offer.block, offer.version, offer.newest) == ("rsi", 1, 2)
    check_words("changed", offer.changed)
    after = edit(before, {"op": "upgrade_block", "id": "rsi"})
    moved = after.state.document.block("rsi")
    assert (moved.v, moved.set) == (2, {"length": 3})
    assert upgrades_of(after.state.document) == []
    assert meaning_of(after.state.document) != meaning_of(before.document)
    assert next(c.text.en for c in changes(before.document, after.state.document)) == (
        "“Overnight jump” now works out version 2 of its maths."
    )
    back = edit(after.state, *after.undo)
    assert meaning_of(back.state.document) == meaning_of(before.document)
    # nothing newer: the edit changes nothing
    same = edit(after.state, {"op": "upgrade_block", "id": "rsi"})
    assert same.state.document == after.state.document


def test_the_offer_says_how_the_signals_differ(gap: str) -> None:
    old = full_check(_old_document()).rules
    after = edit(state(_old_document()), {"op": "upgrade_block", "id": "rsi"})
    names = [_bars("A.US", 1), _bars("B.US", 2)]
    found = signal_difference(old, after.check.rules, names, bars=200)
    assert found.names == 2 and found.days == 200
    assert found.differ > 0 and len(found.examples) <= 5
    assert found.after - found.before == sum(1 if x[2] else -1 for x in _all(old, after, names))
    alike = signal_difference(old, old, names, bars=200)
    assert alike.differ == 0 and alike.before == alike.after == found.before


def _all(old, after, names):
    return signal_difference(old, after.check.rules, names, bars=200, examples=10_000).examples


#: What every measure answers on fixed bars. A change here changes what
#: strategies already built compute: make a new version of the block instead
#: (docs/design/visual-studio.md section 7), and only add its line.
ANSWERS = Path(__file__).with_name("block_answers.json")


def _answers() -> dict[str, list[float | None]]:
    bars = _bars("A.US", 7, 400)
    shaped = {
        c: v * f for (c, v), f in zip(bars.raw.items(), (0.99, 1.02, 0.97, 1, 1), strict=True)
    }
    bars = NameBars(bars.ticker, bars.timestamps, shaped, bars.adjustment)
    out: dict[str, list[float | None]] = {}
    for kind in sorted(block_registry()):
        for block in block_versions(kind):
            if not kind.startswith("measure.") or block.only_for or kind == "measure.score":
                continue
            settings = block.Settings.model_validate(dict(block.start))
            doc = copy.deepcopy(DIP)
            doc["blocks"][1] = {
                "id": "rsi",
                "kind": kind,
                "v": block.version,
                "set": settings.model_dump(mode="json", exclude_none=True, by_alias=True),
                "in": {"prices": "names"},
            }
            rules = full_check(doc).rules
            assert rules is not None, kind
            ind = next(i for i in rules.indicators if i.id == "rsi")
            pair = measure_series(ind, bars, 300, start=380)
            out[f"{kind}@{block.version}"] = [
                None if np.isnan(v) else float(f"{v:.9g}") for v in pair.current[::5]
            ]
    return out


def test_a_block_never_changes_its_answer_without_a_new_version() -> None:
    kept = json.loads(ANSWERS.read_text(encoding="utf-8"))
    now = _answers()
    assert set(now) == set(kept), "a new block or version adds its line, none ever goes"
    for name, values in kept.items():
        assert None not in values, f"{name} needs more candles to say anything"
        assert now[name] == pytest.approx(values, rel=1e-7), (
            f"{name} answers differently: old strategies would change. Make a new version"
        )


def test_rules_open_as_the_version_that_reads_them() -> None:
    for kind in block_registry():
        if isinstance(get_block(kind), Measure):
            readers = {b.reads_as() for b in block_versions(kind)}
            assert len(readers) == len(block_versions(kind)), "each version reads its own rules"
    opened = open_rules(validate_spec(full_check(DIP).rules.model_dump()).model_dump())
    assert {b.v for b in opened.document.blocks} == {1}
    assert nodes_of(opened.document, skip=())


# ---- what changed, in words -------------------------------------------------------


def _said(*edits: dict) -> list[tuple[str, str]]:
    before = state()
    after = edit(before, *edits).state.document
    found = changes(before.document, after)
    for change in found:
        check_words(change.kind, change.text)
    return [(c.kind, c.text.en) for c in found]


def test_each_change_is_one_sentence() -> None:
    assert _said() == []
    assert _said({"op": "set_view", "id": "rsi", "view": {"x": 1, "y": 2}}) == []
    assert _said({"op": "set_fields", "id": "avg", "set": {"period": 100}}) == [
        ("changed", "“Average price”: “Length” went from 50 to 100.")
    ]
    assert _said({"op": "set_fields", "id": "hold", "set": {"stop_loss": 0.1}}) == [
        ("changed", "“Hold”: “Sell after a fall of” went from 8% to 10%.")
    ]
    assert _said({"op": "set_fields", "id": "hold", "set": {"stop_loss": None}}) == [
        ("changed", "“Hold”: “Sell after a fall of” went from 8% to nothing.")
    ]
    assert _said(
        {"op": "set_fields", "id": "buy", "set": {"all": [["a", "<", 25], ["b", ">", "c"]]}}
    ) == [("changed", "“Buy or sell when (buy)”: a limit went from 30 to 25.")]
    assert _said({"op": "set_fields", "id": "buy", "set": {"all": [["a", "<", 25]]}}) == [
        ("changed", "The conditions of “Buy or sell when (buy)” changed.")
    ]
    assert _said({"op": "connect", "to": "hold", "input": "rank", "from": "close"}) == [
        ("changed", "“Hold”: “Best by” now reads “Price”.")
    ]
    assert _said({"op": "set_off", "id": "sell", "off": True}) == [
        ("changed", "Switched “Buy or sell when (sell)” off.")
    ]
    assert _said({"op": "set_text", "name": "Dip", "description": "x", "hypothesis": "y"}) == [
        ("text", "Renamed to “Dip”."),
        ("text", "The notes changed."),
        ("text", "The reason why it should work changed."),
    ]


def test_added_and_removed_blocks_are_named() -> None:
    said = _said(
        {"op": "remove_block", "id": "sell"},
        {"op": "add_block", "block": {"kind": "measure.atr", "in": {"prices": "names"}}},
    )
    assert ("removed", "Removed “Buy or sell when (sell)”.") in said
    assert [k for k, _ in said].count("added") == 1


def test_a_typed_list_says_how_many_are_new() -> None:
    doc = copy.deepcopy(DIP)
    doc["blocks"][0] = {"id": "names", "kind": "names.typed", "set": {"tickers": ["A.US", "B.US"]}}
    after = copy.deepcopy(doc)
    after["blocks"][0]["set"]["tickers"] = ["B.US", "C.US", "D.US"]
    (change,) = changes(FlowDocument.model_validate(doc), FlowDocument.model_validate(after))
    assert change.text.en == "“Stocks you type”: 2 stocks became 3, 2 of them new."


def test_a_range_the_lab_may_try_is_named_as_a_change() -> None:
    """A lab run then counts more tries, so nobody accepts one unsaid."""
    plain = state(DIP)
    span = {"op": "set_try", "id": "rsi", "field": "period", "low": 10, "high": 20}
    row = {"op": "set_try", "id": "buy", "field": "all[0]", "low": 25, "high": 35}
    tried = edit(plain, span, row).state
    said = [c.text for c in changes(plain.document, tried.document)]
    assert [w.en.split(": ")[1] for w in said] == [
        "the lab may now try 10 to 20 for “Length”.",
        "the lab may now try 25 to 35 for “a condition”.",
    ]
    assert "από 10 έως 20" in said[0].el
    back = [c.text.en for c in changes(tried.document, plain.document)]
    assert len(back) == 2 and all("no longer tries" in text for text in back)
