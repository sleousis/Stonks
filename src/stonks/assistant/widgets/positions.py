"""A portfolio as a positions table (get_portfolio, CHAT-GENUI-2, CHAT-GENUI-7).

Stamped PAPER or LIVE from the book's own ``live`` answer. An empty book
is still a positions card with its cash, never a blank one.
"""

from __future__ import annotations

from typing import Any

from stonks.assistant.widgets._base import Shaped, as_of_ms, markdown_table, open_in, stamp_of

KIND = "positions"
TOOLS = ("get_portfolio",)
COLUMNS = ("ticker", "quantity", "price", "market_value", "weight", "unrealized_pnl")


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    if not isinstance(result, dict) or not isinstance(result.get("positions"), list):
        return None
    positions = [p for p in result["positions"] if isinstance(p, dict)]
    shown = positions[:rows]
    table = [[p.get(c) for c in COLUMNS] for p in shown]
    currency = result.get("currency")
    head = f"Cash {result.get('cash')} {currency or ''}, total {result.get('total_value')}"
    taken = as_of_ms(result.get("taken_at"))
    return Shaped(
        data={
            "columns": list(COLUMNS),
            "rows": table,
            "numeric": list(range(1, len(COLUMNS))),
            "currency": currency,
        },
        markdown=head.strip() + "\n\n" + markdown_table(list(COLUMNS), table),
        total_rows=len(positions),
        shown_rows=len(shown),
        mode=stamp_of(result),
        open_in=open_in(tool, arguments, result),
        caption={"asOf": taken} if taken else None,
    )
