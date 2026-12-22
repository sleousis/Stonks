"""The compute tool (CHAT-GRND-8, CHAT-GRND-15).

A money or return figure in a chat answer must come from Stonks, not from
the model's own arithmetic. ``compute_figure`` is a meta tool the chat loop
answers itself: it does the sum in Stonks code over inputs that each appear
in the turn's tool data or the person's own messages, so the result is a
tool value the grounding check can match. The console's "Compute it" on a
figure marked "Not from Stonks data" asks the model to call it.

Pure functions only: no tool, store or model call.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Mapping, Sequence
from typing import Any

from stonks.assistant.model import ToolSpec

COMPUTE_TOOL = "compute_figure"

#: Each kind and the inputs it needs, in order.
INPUTS: dict[str, tuple[str, ...]] = {
    "return": ("start_value", "end_value"),
    "pnl": ("entry_price", "exit_price", "quantity"),
    "position_value": ("quantity", "price"),
    "position_size": ("equity", "weight_pct", "price"),
}
#: Inputs a person may state themselves (a target weight), not read from data.
CHOSEN_INPUTS: frozenset[str] = frozenset({"weight_pct"})
#: How far an input may sit from a Stonks value: the model rounds what it read.
INPUT_SLACK = 0.005
INPUT_REL_SLACK = 1e-6


class ComputeError(ValueError):
    """Inputs the compute tool cannot use. The message is for the model."""


def _numbers(kind: str, inputs: Mapping[str, Any]) -> dict[str, float]:
    if kind not in INPUTS:
        raise ComputeError(f"unknown kind {kind!r}: choose one of {sorted(INPUTS)}")
    out: dict[str, float] = {}
    for name in INPUTS[kind]:
        if name not in inputs:
            raise ComputeError(f"{kind} needs {name}")
        value = inputs[name]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ComputeError(f"{name} must be a number")
        if not math.isfinite(value):
            raise ComputeError(f"{name} must be a finite number")
        out[name] = float(value)
    return out


def compute(kind: str, inputs: Mapping[str, Any]) -> dict[str, Any]:
    """The figure of ``kind`` from ``inputs``. :class:`ComputeError` when
    an input is missing or unusable."""
    n = _numbers(kind, inputs)
    out: dict[str, Any] = {"kind": kind, "inputs": n}
    if kind == "return":
        if n["start_value"] == 0:
            raise ComputeError("start_value is zero: a return needs a non-zero start")
        out.update(value=round((n["end_value"] / n["start_value"] - 1.0) * 100.0, 4), unit="%")
    elif kind == "pnl":
        out.update(value=round((n["exit_price"] - n["entry_price"]) * n["quantity"], 4))
    elif kind == "position_value":
        out.update(value=round(n["quantity"] * n["price"], 4))
    else:
        if n["price"] <= 0:
            raise ComputeError("price must be above zero")
        shares = math.floor(n["equity"] * n["weight_pct"] / 100.0 / n["price"])
        out.update(value=shares, unit="shares", notional=round(shares * n["price"], 4))
    return out


def unknown_inputs(inputs: Mapping[str, Any], known: Sequence[float]) -> list[str]:
    """The inputs whose value no tool result of the turn and no message of
    the person holds (within rounding). Chosen inputs (a weight) pass."""
    values = sorted(abs(v) for v in known)
    missing: list[str] = []
    for name, value in inputs.items():
        if name in CHOSEN_INPUTS or isinstance(value, bool) or not isinstance(value, int | float):
            continue
        target = abs(float(value))
        slack = max(INPUT_SLACK, INPUT_REL_SLACK * target)
        i = bisect.bisect_left(values, target - slack)
        if not (i < len(values) and values[i] <= target + slack):
            missing.append(name)
    return missing


def spec() -> ToolSpec:
    """The meta tool every chat request carries."""
    names = sorted({n for need in INPUTS.values() for n in need})
    return ToolSpec(
        COMPUTE_TOOL,
        "Compute a money or return figure (return in %, P&L, position value, position size) "
        "in Stonks instead of doing the sum yourself. Every input must be a value a tool "
        "returned in this turn or the person wrote. return: start_value, end_value. "
        "pnl: entry_price, exit_price, quantity. position_value: quantity, price. "
        "position_size: equity, weight_pct, price.",
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(INPUTS)},
                "inputs": {
                    "type": "object",
                    "properties": {n: {"type": "number"} for n in names},
                },
            },
            "required": ["kind", "inputs"],
        },
    )


__all__ = [
    "COMPUTE_TOOL",
    "INPUTS",
    "ComputeError",
    "compute",
    "spec",
    "unknown_inputs",
]
