"""Prices as a chart (get_bars)."""

from __future__ import annotations

from typing import Any

from stonks.assistant.widgets._base import Shaped, markdown_table, rows_of

KIND = "price_chart"
TOOLS = ("get_bars",)
MAX_POINTS = 2000
_TIME_KEYS = ("timestamp", "date", "t", "time")


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    bars = rows_of(result)
    if not bars:
        return None
    key = next((k for k in _TIME_KEYS if k in bars[0]), None)
    if key is None or "close" not in bars[0]:
        return None
    points = [{"t": b[key], "close": b["close"]} for b in bars if b.get("close") is not None]
    points = points[-MAX_POINTS:]
    meta = result if isinstance(result, dict) else {}
    ticker = str(arguments.get("ticker") or meta.get("ticker") or "")
    interval = str(arguments.get("interval") or meta.get("interval") or "1d")
    adjusted = bool(meta.get("adjusted", arguments.get("adjusted", True)))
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
        open_in={"path": "/market", "query": {"ticker": ticker, "interval": interval}},
        caption={"adjusted": adjusted, "interval": interval},
    )
