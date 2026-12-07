"""Widget shapers: a tool result as a widget the console renders (D15, CHAT-GENUI-2).

One module per widget kind in this package, discovered at import (no
central list). Each module has ``KIND``, ``TOOLS`` (the tools it shapes;
empty for a fallback) and ``shape(tool, arguments, result, rows)``
returning the widget's ``data`` plus its row counts, or None when the
result does not fit. The first shaper that answers wins; ``table`` and
``empty`` are fallbacks for any list result.

Every widget carries ``fallbackMarkdown``, so a console that does not know
the kind still shows the figures.
"""

from __future__ import annotations

import importlib
import pkgutil
from functools import cache
from types import ModuleType
from typing import Any

from stonks.assistant.widgets._base import Shaped, markdown_table, rows_of


@cache
def shapers() -> tuple[ModuleType, ...]:
    found: list[ModuleType] = []
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        found.append(importlib.import_module(f"{__name__}.{info.name}"))
    # specific shapers first, fallbacks (no TOOLS) last
    return tuple(
        sorted(found, key=lambda m: (not getattr(m, "TOOLS", ()), getattr(m, "ORDER", 50)))
    )


def shape(
    tool: str, arguments: dict[str, Any], result: Any, *, tool_call_id: str, rows: int = 20
) -> dict[str, Any] | None:
    """The widget event value for one tool result, or None."""
    for module in shapers():
        tools = getattr(module, "TOOLS", ())
        if tools and tool not in tools:
            continue
        try:
            shaped: Shaped | None = module.shape(tool, arguments, result, rows)
        except (KeyError, TypeError, ValueError, AttributeError):
            shaped = None  # a result of an unexpected shape: no widget, never a crash
        if shaped is None:
            continue
        out: dict[str, Any] = {
            "toolCallId": tool_call_id,
            "kind": module.KIND,
            "version": 1,
            "data": shaped.data,
            "fallbackMarkdown": shaped.markdown,
        }
        if shaped.total_rows is not None:
            out["totalRows"] = shaped.total_rows
            out["shownRows"] = shaped.shown_rows
        if shaped.mode:
            out["mode"] = shaped.mode
        if shaped.open_in:
            out["openInStonks"] = shaped.open_in
        if shaped.caption:
            out["caption"] = shaped.caption
        return out
    return None


__all__ = ["Shaped", "markdown_table", "rows_of", "shape", "shapers"]
