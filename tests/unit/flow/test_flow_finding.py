"""Blocks found for an idea in plain words (REQ-FLOW-AI-1, -2)."""

from __future__ import annotations

import json

import pytest

from stonks.strategies.flow.finding import compact, every_block, find_blocks
from stonks.strategies.flow.registry import block_registry


@pytest.mark.parametrize(
    ("idea", "kind"),
    [
        ("50 day average", "measure.sma"),
        ("rsi below 30", "measure.rsi"),
        ("rebalance every month", "decide.schedule"),
        ("equal weight", "size.equal"),
        ("a new 20 day high", "measure.donchian_high"),
        ("hold at most 10", "decide.hold"),
        ("sell after a fall of 8%", "decide.hold"),
        ("momentum", "measure.roc"),
        ("cheap companies by earnings", "measure.earnings_yield"),
        ("μέσος όρος 200 ημερών", "measure.sma"),
        ("όγκος", "measure.volume"),
        ("measure.zscore", "measure.zscore"),
    ],
)
def test_the_block_is_among_the_few(idea, kind):
    found = find_blocks(idea)
    assert kind in [b.kind for b in found.blocks] and len(found.blocks) <= 3
    assert found.missing == ()


def test_what_no_block_does_is_missing():
    assert [m.id for m in find_blocks("good news").missing] == ["news"]
    assert find_blocks("").blocks == ()


def test_only_offered_blocks_are_found():
    offered = {b.kind for b in block_registry().values() if b.offered}
    assert set(every_block()) == offered


@pytest.mark.parametrize(
    "block", [b for b in block_registry().values() if b.offered], ids=lambda b: b.kind
)
def test_a_short_form_has_what_a_change_needs(block):
    short = compact(block)
    assert len(json.dumps(short)) < 2_500
    assert set(short.get("in", {})) >= {i.name for i in block.inputs if i.required}
