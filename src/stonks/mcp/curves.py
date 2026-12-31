"""Curves in a result, told by their ends.

A chart draws a curve point by point. A tool's reader needs where it starts
and ends, and the figures next to it, and a curve of a few years would push
those figures over the result cap (:mod:`stonks.mcp.result_cap`). So a tool
that returns a run's result sends each curve as its first point, its last
point and how many points it has.
"""

from __future__ import annotations

from typing import Any, cast

#: The fields of one curve point: a day or a time, and a value.
_POINTS = (frozenset({"timestamp", "value"}), frozenset({"date", "value"}))


def _is_curve(value: list[Any]) -> bool:
    return bool(value) and all(isinstance(p, dict) and frozenset(p) in _POINTS for p in value)


def without_curves(value: Any) -> Any:
    """``value`` with every curve in it, at any depth, replaced by
    ``{"first", "last", "count"}``. Everything else stays as it is."""
    if isinstance(value, dict):
        fields = cast("dict[str, Any]", value)
        return {key: without_curves(inner) for key, inner in fields.items()}
    if isinstance(value, list):
        rows = cast("list[Any]", value)
        if _is_curve(rows):
            return {"first": rows[0], "last": rows[-1], "count": len(rows)}
        return [without_curves(row) for row in rows]
    return value
