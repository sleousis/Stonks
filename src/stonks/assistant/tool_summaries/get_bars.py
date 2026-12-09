"""Prices: "AAPL.US · 2025-01-02 to 2025-12-31 · daily" and "252 rows"."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.assistant.tool_summaries import SEP, count, default_result

VERB = "Pulling prices for"

_INTERVALS = {"1d": "daily", "1w": "weekly", "1mo": "monthly", "1h": "hourly"}


def summarize_args(args: Mapping[str, Any]) -> str:
    raw = args.get("tickers") or args.get("ticker") or []
    tickers = [t.strip() for t in raw.split(",")] if isinstance(raw, str) else [str(t) for t in raw]
    tickers = [t for t in tickers if t]
    head = ", ".join(tickers[:3]) + (f" +{len(tickers) - 3}" if len(tickers) > 3 else "")
    dates = " to ".join(str(args[k]) for k in ("start", "end") if args.get(k))
    interval = str(args.get("interval") or "")
    every = _INTERVALS.get(interval, interval)
    return SEP.join(p for p in (head, dates, every) if p)


def summarize_result(result: Any) -> str:
    if isinstance(result, dict):
        bars = result.get("bars") or result.get("rows")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if isinstance(bars, list):
            return count(len(bars), "row")  # pyright: ignore[reportUnknownArgumentType]
    return default_result(result)
