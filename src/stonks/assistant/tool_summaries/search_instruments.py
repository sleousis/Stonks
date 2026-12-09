"""A ticker search: "AAPL" and "3 matches"."""

from __future__ import annotations

from typing import Any

from stonks.assistant.tool_summaries import count, default_result

VERB = "Searching tickers for"


def summarize_result(result: Any) -> str:
    rows = result
    if isinstance(result, dict):
        rows = next(
            (
                result[k]
                for k in ("matches", "results", "items", "rows")
                if isinstance(result.get(k), list)
            ),  # pyright: ignore[reportUnknownMemberType]
            None,
        )
    if isinstance(rows, list):
        return count(len(rows), "match", "matches")  # pyright: ignore[reportUnknownArgumentType]
    return default_result(result)
