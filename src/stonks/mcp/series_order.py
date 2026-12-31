"""Which lists of a tool result run oldest first, so a cut keeps the end.

A result is cut in more than one place: the cap on every tool result
(:mod:`stonks.mcp.result_cap`) and the shortening before the chat's model
reads it (:mod:`stonks.assistant.context`). Most lists come newest or best
first, so a cut keeps the start. A time series ends with today, so its cut
must keep the end: the last close is the newest one, never an old one.

A new tool that returns such a series without paging gets a row here. A tool
that takes an ``offset`` never does: the next page starts where this one ends.
"""

from __future__ import annotations

#: Tool name -> its top-level lists that run oldest first.
NEWEST_LAST: dict[str, tuple[str, ...]] = {
    "get_bars": ("bars",),
    "get_chart": ("bars", "fills", "signals"),
    "get_insights": ("monthly_returns",),
    "get_live_record": ("points", "events"),
    "get_live_stage": ("days",),
    "get_model_version_history": ("items",),
    "get_news": ("sentiment",),
    "get_pnl": ("rows", "base_rows", "corrections"),
    "get_pnl_calendar": ("days", "weeks", "months", "day_notes"),
    "get_shadow_pnl": ("rows",),
    "get_strategy": ("status_history",),
    "get_strategy_history": ("items",),
    "get_tear_sheet": ("curve", "monthly_returns", "status_history"),
}


def newest_last(tool: str) -> tuple[str, ...]:
    """The lists of ``tool``'s result whose newest row is the last one."""
    return NEWEST_LAST.get(tool, ())


def keep_rows[T](rows: list[T], count: int, *, newest: bool) -> list[T]:
    """``count`` rows of a list: the last ones of a series that ends with
    the newest row, else the first ones."""
    if len(rows) <= count:
        return rows
    return rows[len(rows) - count :] if newest else rows[:count]
