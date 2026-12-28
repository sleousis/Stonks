"""Shared pieces of the widget shapers."""

from __future__ import annotations

from collections.abc import Mapping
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


def stamp_of(result: Any) -> str | None:
    """PAPER or LIVE from the book's own answer in a tool result (CHAT-GENUI-7).

    ``live`` (the server's real-money answer) wins. ``mode`` is the follow
    mode (notify, paper, approve, auto), which says nothing about money
    except the literal paper and live stamps some results carry.
    """
    if not isinstance(result, Mapping):
        return None
    live = result.get("live")  # pyright: ignore[reportUnknownMemberType]
    if isinstance(live, bool):
        return "LIVE" if live else "PAPER"
    stamp = str(result.get("stamp") or result.get("mode") or "").upper()  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return stamp if stamp in ("PAPER", "LIVE") else None


#: The console page that shows what a tool read (CHAT-GENUI-6), and the
#: arguments it takes as query parameters. Every path is a real console route.
PAGES: dict[str, tuple[str, tuple[str, ...]]] = {
    "list_orders": ("/orders", ("ticker", "strategy")),
    "list_fills": ("/orders/fills", ()),
    "list_order_drafts": ("/orders/approvals", ()),
    "list_tickets": ("/orders/approvals", ()),
    "list_portfolios": ("/portfolios", ()),
    "list_portfolio_snapshots": ("/insights/history", ()),
    "list_strategies": ("/strategies", ()),
    "list_watchlists": ("/watchlists", ()),
    "list_price_alerts": ("/notifications/price-alerts", ()),
    "list_universes": ("/universes", ()),
    "list_lab_runs": ("/lab/ledger", ()),
    "list_trial_ledger": ("/lab/ledger", ()),
    "list_journal_trades": ("/journal", ()),
    "list_risk_snapshots": ("/insights/risk", ()),
    "list_cash_flows": ("/insights/cash-flows", ()),
    "list_plans": ("/plans", ()),
    "list_halts": ("/ops/halts", ()),
    "list_jobs": ("/ops/jobs", ()),
    "run_screen": ("/screener", ()),
    "list_screens": ("/screener", ()),
    "list_screen_presets": ("/screener", ()),
    "get_bars": ("/data", ()),
    "get_portfolio": ("/insights", ()),
    "get_pnl": ("/insights", ()),
}

#: Tools whose page shows one portfolio: the link carries which one, and the
#: console selects it before it opens the page (the page has no URL for it).
BOOK_TOOLS = frozenset({"get_portfolio", "get_pnl", "list_portfolio_snapshots"})


def open_in(tool: str, arguments: Mapping[str, Any], result: Any = None) -> dict[str, Any] | None:
    """The Open in Stonks link for a tool result, or None when no page matches."""
    page = PAGES.get(tool)
    if page is None:
        return None
    path, params = page
    query = {p: str(arguments[p]) for p in params if arguments.get(p)}
    link: dict[str, Any] = {"path": path, "query": query}
    if tool in BOOK_TOOLS:
        portfolio = arguments.get("portfolio_id")
        if not portfolio and isinstance(result, Mapping):
            portfolio = result.get("portfolio_id")  # pyright: ignore[reportUnknownMemberType]
        if portfolio:
            link["portfolio"] = str(portfolio)  # pyright: ignore[reportUnknownArgumentType]
    return link


def as_of_ms(value: Any) -> int | None:
    """An ISO day or time as epoch ms (a caption's as-of), or None."""
    if not isinstance(value, str) or not value:
        return None
    from datetime import UTC, datetime

    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return int(when.timestamp() * 1000)
