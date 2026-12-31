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

from functools import cache
from types import ModuleType
from typing import Any

from stonks.assistant.widgets._base import Shaped, markdown_table, rows_of
from stonks.core.discovery import public_modules


@cache
def shapers() -> tuple[ModuleType, ...]:
    found = public_modules(__name__, skip=())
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
        caption = dict(shaped.caption or {})
        label = result_label(tool, result)
        if label and "label" not in caption:
            caption["label"] = label
        if caption:
            out["caption"] = caption
        return out
    return None


#: Tools whose results are backtests or lab runs (past prices, not a promise).
BACKTEST_TOOLS: frozenset[str] = frozenset(
    {
        "run_backtest",
        "replay_strategy_plan",
        "run_lab",
        "run_sweep",
        "run_draft_backtest",
        "run_draft_lab",
        "list_draft_backtests",
        "run_options_backtest",
        "list_ledger_runs",
        "get_ledger_run",
    }
)


def result_label(tool: str, result: Any) -> str | None:
    """``model_forecast`` or ``backtest`` for a widget that shows one, so
    the console labels it (CHAT-GRND-11). A forecast is a tool named for one
    or a result that says it is one."""
    says_forecast = isinstance(result, dict) and bool(result.get("forecast"))  # pyright: ignore[reportUnknownMemberType]
    if "forecast" in tool or says_forecast:
        return "model_forecast"
    if tool in BACKTEST_TOOLS or "backtest" in tool:
        return "backtest"
    return None


__all__ = [
    "BACKTEST_TOOLS",
    "Shaped",
    "markdown_table",
    "result_label",
    "rows_of",
    "shape",
    "shapers",
]
