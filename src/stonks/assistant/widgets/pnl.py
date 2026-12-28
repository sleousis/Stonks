"""Profit and loss as a card (get_pnl, CHAT-GENUI-2, CHAT-GENUI-7).

Every figure is read from the tool result: the latest value, the last
day's change, the change over the rows less deposits and withdrawals, and
the costs. A shadow book carries no stamp: it is never money.
"""

from __future__ import annotations

from typing import Any

from stonks.assistant.widgets._base import Shaped, as_of_ms, markdown_table, open_in, stamp_of

KIND = "pnl"
TOOLS = ("get_pnl",)


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    if not isinstance(result, dict) or not isinstance(result.get("rows"), list):
        return None
    days = [r for r in result["rows"] if isinstance(r, dict)]
    if not days:
        return None
    first, last = days[0], days[-1]
    value = _num(last.get("total_value"))
    start = _num(first.get("total_value"))
    flows = _num(result.get("net_flows")) or 0.0
    moves = result.get("unconfirmed_inflows") or []
    open_money = sum(_num(m.get("amount")) or 0.0 for m in moves if isinstance(m, dict))
    costs = result.get("costs")
    # The server's change with deposits and withdrawals taken out, when it has one.
    change = _num(costs.get("total")) if isinstance(costs, dict) else None
    if change is None and value is not None and start is not None:
        change = round(value - start - flows - open_money, 2)
    items: list[dict[str, Any]] = [
        {"label": "Value", "value": value},
        {"label": "Day change", "value": _num(last.get("daily_change"))},
        {"label": "Change over the range", "value": change},
    ]
    if flows:
        items.append({"label": "Deposits less withdrawals", "value": flows})
    if open_money:
        items.append(
            {"label": "Cash went up, not confirmed as a deposit (not final)", "value": open_money}
        )
    if isinstance(costs, dict):
        for key, label in (("fees", "Fees"), ("financing", "Financing"), ("slippage", "Slippage")):
            cost = _num(costs.get(key))
            if cost:
                items.append({"label": label, "value": -cost})
    currency = str(result.get("base_currency") or "")
    as_of = as_of_ms(result.get("as_of"))
    md = markdown_table(
        ["Item", f"Value ({currency})" if currency else "Value"],
        [[i["label"], i["value"]] for i in items],
    )
    return Shaped(
        data={
            "currency": currency,
            "items": items,
            "from": first.get("day"),
            "to": last.get("day"),
        },
        markdown=md,
        mode=stamp_of(result) if result.get("strategy_id") is None else None,
        open_in=open_in(tool, arguments, result),
        caption={"asOf": as_of} if as_of else None,
    )
