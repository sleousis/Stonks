"""A portfolio read: "3 positions"."""

from __future__ import annotations

from typing import Any

from stonks.assistant.tool_summaries import count, default_result

VERB = "Reading your portfolio"


def summarize_result(result: Any) -> str:
    if isinstance(result, dict):
        positions = result.get("positions")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if isinstance(positions, list):
            return count(len(positions), "position")  # pyright: ignore[reportUnknownArgumentType]
    return default_result(result)
