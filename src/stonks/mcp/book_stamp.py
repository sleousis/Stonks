"""PAPER or LIVE on every MCP result about a portfolio (REQ-API-MCP-18).

Order, ticket, draft, preview and portfolio views carry ``mode`` and
``live`` from the API (REQ-API-WRITE-5). Every other tool that takes a
``portfolio_id`` (risk, journal, tax, live stage, cash flows, ...) gains a
``book`` object: the portfolio's id, mode and live flag, read from
``GET /api/portfolios/trading-modes``, the same answer the console shows. A tool called
without ``portfolio_id`` is about the caller's default book, so it gets
that book's stamp.

Like the result cap, this wraps each registered tool's function, so it holds
for ``stonks mcp``, the remote server and the in-app assistant.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from typing import Any

from anyio import to_thread
from mcp.server import MCPServer

from stonks.logging import get_logger

_log = get_logger("stonks.mcp.book_stamp")
_MARK = "__stonks_book_stamp__"

#: Reads the caller's books (``GET /api/portfolios/trading-modes``).
Portfolios = Callable[[], Awaitable[Any]]


def carries_stamp(value: Any) -> bool:
    """The result is itself a stamped view (``mode`` and ``live`` on top)."""
    return isinstance(value, dict) and "live" in value and "mode" in value


def book_of(portfolios: Any, portfolio_id: str | None) -> dict[str, Any] | None:
    """``{"portfolio_id", "mode", "live"}`` of ``portfolio_id`` (None: the
    default book) in a trading-modes answer, or None when absent. A book a
    broker connection syncs adds ``last_sync_at`` and ``last_sync_status``."""
    rows = portfolios.get("items", []) if isinstance(portfolios, dict) else portfolios or []
    for row in rows:
        if not isinstance(row, dict):
            continue
        pid = row.get("portfolio_id")
        if pid == portfolio_id or (portfolio_id is None and row.get("is_default")):
            book = {"portfolio_id": pid, "mode": row.get("mode"), "live": row.get("live")}
            if row.get("last_sync_at"):
                # a broker-synced book names its last sync (CHAT-GRND-20)
                book["last_sync_at"] = row["last_sync_at"]
                book["last_sync_status"] = row.get("last_sync_status")
            return book
    return None


def _stamped(
    fn: Callable[..., Any], *, is_async: bool, portfolios: Portfolios
) -> Callable[..., Any]:
    @functools.wraps(fn)
    async def tool(**kwargs: Any) -> Any:
        if is_async:
            result = await fn(**kwargs)
        else:
            result = await to_thread.run_sync(functools.partial(fn, **kwargs))
        if isinstance(result, list):
            result = {"items": result}
        if not isinstance(result, dict) or carries_stamp(result) or "book" in result:
            return result
        try:
            book = book_of(await portfolios(), kwargs.get("portfolio_id"))
        except Exception as exc:  # the tool's own answer still goes back
            _log.warning("mcp.book_stamp_failed", error=str(exc))
            return result
        return result if book is None else {**result, "book": book}

    setattr(tool, _MARK, True)
    return tool


def install_book_stamp(server: MCPServer, portfolios: Portfolios) -> None:
    """Wrap every tool on ``server`` that takes a ``portfolio_id``."""
    for tool in server._tool_manager.list_tools():
        if getattr(tool.fn, _MARK, False):
            continue
        if "portfolio_id" not in (tool.parameters.get("properties") or {}):
            continue
        tool.fn = _stamped(tool.fn, is_async=tool.is_async, portfolios=portfolios)
        tool.is_async = True
