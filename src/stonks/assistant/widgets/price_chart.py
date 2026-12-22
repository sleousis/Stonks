"""Prices as a chart (get_bars)."""

from __future__ import annotations

import re
from typing import Any

from stonks.assistant.widgets._base import Shaped, markdown_table, rows_of

KIND = "price_chart"
TOOLS = ("get_bars",)
MAX_POINTS = 2000
_TIME_KEYS = ("timestamp", "date", "t", "time")
#: A ticker that is safe as one path segment of the chart page's link.
_SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._^=-]{0,39}")


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    bars = rows_of(result)
    if not bars:
        return None
    key = next((k for k in _TIME_KEYS if k in bars[0]), None)
    if key is None or "close" not in bars[0]:
        return None
    meta = result if isinstance(result, dict) else {}
    # Adjusted closes by default, so a split or a dividend never reads as a
    # crash; the caption says which (CHAT-GENUI-23). Bars without adjusted
    # closes plot the traded ones and say "unadjusted".
    wanted = bool(meta.get("adjusted", arguments.get("adjusted", True)))
    adjusted = wanted and any(b.get("adj_close") is not None for b in bars)
    field = "adj_close" if adjusted else "close"
    points = [{"t": b[key], "close": b[field]} for b in bars if b.get(field) is not None]
    points = points[-MAX_POINTS:]
    ticker = str(arguments.get("ticker") or meta.get("ticker") or "")
    interval = str(arguments.get("interval") or meta.get("interval") or "1d")
    last = points[-1] if points else None
    md = markdown_table(["Date", "Close"], [[p["t"], p["close"]] for p in points[-rows:]])
    return Shaped(
        data={
            "ticker": ticker,
            "interval": interval,
            "currency": meta.get("currency"),
            "adjusted": adjusted,
            "points": points,
        },
        markdown=(f"{ticker} {interval}, last close {last['close']}\n\n" if last else "") + md,
        open_in={
            "path": f"/charts/{ticker}" if _SAFE.fullmatch(ticker) else "/charts",
            "query": {},
        },
        caption={"adjusted": adjusted, "interval": interval},
    )
