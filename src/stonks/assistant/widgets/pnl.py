"""Profit and loss as a card (get_pnl, CHAT-GENUI-2, CHAT-GENUI-7).

Every figure is read from the tool result: the latest value, the last
day's change, the change over the range less deposits and withdrawals, and
the costs. A long range arrives with its newest days only (the result cap):
the figures still cover the whole range, so its first day comes from the
returns, and a change only the missing days could give stays empty. A
shadow book carries no stamp: it is never money.
"""

from __future__ import annotations

from typing import Any

from stonks.assistant.widgets._base import Shaped, as_of_ms, markdown_table, open_in, stamp_of

KIND = "pnl"
TOOLS = ("get_pnl",)


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _range_start(result: dict[str, Any]) -> Any:
    """The first day the server's figures cover, or None when it names none."""
    returns = result.get("returns")
    for figure in returns if isinstance(returns, list) else []:
        if isinstance(figure, dict) and figure.get("start_day"):
            return figure["start_day"]
    return None


def _day_change(result: dict[str, Any], last: dict[str, Any]) -> float | None:
    """The day change every page shows, deposits taken out. The row's own
    counts them, so it stands in only for a book without the headline."""
    headline = result.get("day_change")
    if isinstance(headline, dict):
        return _num(headline.get("change"))
    return _num(last.get("daily_change"))


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    if not isinstance(result, dict) or not isinstance(result.get("rows"), list):
        return None
    days = [r for r in result["rows"] if isinstance(r, dict)]
    if not days:
        return None
    last = days[-1]
    cut = isinstance(result.get("truncated"), dict)
    first_day = _range_start(result) if cut else days[0].get("day")
    value = _num(last.get("total_value"))
    start = None if cut else _num(days[0].get("total_value"))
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
        {"label": "Day change", "value": _day_change(result, last)},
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
            "from": first_day,
            "to": last.get("day"),
        },
        markdown=md,
        mode=stamp_of(result) if result.get("strategy_id") is None else None,
        open_in=open_in(tool, arguments, result),
        caption={"asOf": as_of} if as_of else None,
    )
