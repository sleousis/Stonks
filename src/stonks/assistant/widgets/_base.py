"""Shared pieces of the widget shapers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Shaped:
    data: Any
    markdown: str
    total_rows: int | None = None
    shown_rows: int | None = None
    mode: str | None = None
    open_in: dict[str, Any] | None = None
    caption: dict[str, Any] | None = None


def rows_of(result: Any) -> list[dict[str, Any]] | None:
    """The first list of objects in a result (itself, or under a common key)."""
    if isinstance(result, list):
        items: list[Any] = list(result)  # pyright: ignore[reportUnknownArgumentType]
        return items if all(isinstance(i, dict) for i in items) else None
    if isinstance(result, dict):
        for key in ("items", "rows", "bars", "positions", "results", "data"):
            value = result.get(key)  # pyright: ignore[reportUnknownMemberType]
            if isinstance(value, list):
                return rows_of(value)
    return None


def markdown_table(columns: list[str], rows: list[list[Any]]) -> str:
    head = "| " + " | ".join(columns) + " |\n|" + "---|" * len(columns)
    body = "\n".join("| " + " | ".join("" if v is None else str(v) for v in r) + " |" for r in rows)
    return head + ("\n" + body if body else "")
