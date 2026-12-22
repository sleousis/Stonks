"""An empty list result: the reason and the next step (CHAT-STATE-6)."""

from __future__ import annotations

from typing import Any

from stonks.assistant.widgets._base import Shaped, open_in

KIND = "empty"
TOOLS: tuple[str, ...] = ()
ORDER = 70

_NEXT: dict[str, tuple[str, str, str | None]] = {
    "get_bars": ("bars", "Fetch prices for it in Data.", "/data"),
    "get_portfolio": ("positions", "Positions appear after the first fill.", "/insights"),
    "list_orders": ("orders", "Orders appear when a strategy or you place one.", "/orders"),
    "list_fills": ("fills", "Fills appear after an order executes.", "/orders"),
    "list_strategies": ("strategies", "Create one in the Studio.", "/studio"),
    "list_portfolios": ("portfolios", "Create one in Portfolios.", "/portfolios"),
}
#: Arguments that narrow a search: only then is a wider search the next step.
_SEARCH_ARGS = ("q", "query", "start", "end", "since", "until")


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    items: Any = result
    if isinstance(result, dict):
        lists = [
            v
            for k, v in result.items()
            if k in ("items", "rows", "bars", "positions", "results") and isinstance(v, list)
        ]
        if not lists:
            return None
        items = lists[0]
    if not isinstance(items, list) or items:
        return None
    searched = any(arguments.get(k) for k in _SEARCH_ARGS)
    step_default = "Try a wider range or another name." if searched else "Nothing here yet."
    thing, step, link = _NEXT.get(tool, ("results", step_default, None))
    subject = str(
        arguments.get("ticker") or arguments.get("portfolio_id") or arguments.get("q") or ""
    )
    return Shaped(
        data={"thing": thing, "subject": subject, "nextStep": step, "link": link},
        markdown=f"No {thing}{' for ' + subject if subject else ''}. {step}",
        total_rows=0,
        shown_rows=0,
        open_in={"path": link, "query": {}} if link else open_in(tool, arguments, result),
    )
