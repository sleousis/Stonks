"""The compute tool (CHAT-GRND-8, CHAT-GRND-15): money and return figures
come from Stonks arithmetic over inputs read from Stonks data, never from the
model's own sums."""

from __future__ import annotations

import pytest

from stonks.assistant import catalog
from stonks.assistant.compute import COMPUTE_TOOL, ComputeError, compute, spec, unknown_inputs


def test_a_return_from_start_and_end_values():
    out = compute("return", {"start_value": 200.0, "end_value": 224.8})
    assert out["kind"] == "return" and out["unit"] == "%"
    assert out["value"] == pytest.approx(12.4)
    assert out["inputs"] == {"start_value": 200.0, "end_value": 224.8}


def test_pnl_position_value_and_size():
    assert (
        compute("pnl", {"entry_price": 10.0, "exit_price": 12.5, "quantity": 40})["value"] == 100.0
    )
    assert compute("position_value", {"quantity": 3, "price": 251.37})["value"] == pytest.approx(
        754.11
    )
    size = compute("position_size", {"equity": 10_000, "weight_pct": 5, "price": 251.37})
    assert size["value"] == 1 and size["unit"] == "shares"
    assert size["notional"] == pytest.approx(251.37)


def test_bad_kinds_and_inputs_are_refused():
    with pytest.raises(ComputeError, match="kind"):
        compute("sharpe", {})
    with pytest.raises(ComputeError, match="start_value"):
        compute("return", {"end_value": 1.0})
    with pytest.raises(ComputeError, match="zero"):
        compute("return", {"start_value": 0, "end_value": 1.0})
    with pytest.raises(ComputeError, match="number"):
        compute("position_value", {"quantity": "three", "price": 2.0})


def test_inputs_must_come_from_the_turns_data():
    known = [200.0, 224.81]
    assert unknown_inputs({"start_value": 200.0, "end_value": 224.81}, known) == []
    assert unknown_inputs({"start_value": 200.0, "end_value": 224.8123}, known) == []
    assert unknown_inputs({"start_value": 199.0, "end_value": 224.81}, known) == ["start_value"]


def test_the_tool_is_a_meta_tool_every_chat_carries():
    assert COMPUTE_TOOL in catalog.META_TOOLS
    assert COMPUTE_TOOL in {s.name for s in catalog.meta_specs()}
    props = spec().parameters["properties"]
    assert set(props["kind"]["enum"]) == {"return", "pnl", "position_value", "position_size"}
