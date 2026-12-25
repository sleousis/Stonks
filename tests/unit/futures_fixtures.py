"""Shared dated contracts and prices for the futures tests."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from stonks.core.futures import FuturesContract

EXPIRIES = {
    "ESH25": date(2025, 3, 21),
    "ESM25": date(2025, 6, 20),
    "ESU25": date(2025, 9, 19),
    "ESZ25": date(2025, 12, 19),
    "ESH26": date(2026, 3, 20),
}


def contract(symbol: str, **over: object) -> FuturesContract:
    last = EXPIRIES[symbol]
    fields: dict[str, object] = {
        "symbol": symbol,
        "root": "ES",
        "exchange": "CME",
        "multiplier": 5.0,
        "tick_size": 0.25,
        "currency": "USD",
        "session": "CMES",
        "first_notice": last,
        "last_trade": last,
        "settlement": "cash",
        "initial_margin": 2_500.0,
    }
    fields.update(over)
    return FuturesContract(**fields)  # type: ignore[arg-type]


def prices(
    symbols: list[str], start: date = date(2025, 1, 2), end: date = date(2025, 12, 31)
) -> pd.DataFrame:
    """Each contract trades for 200 days up to its last trade day, at a
    spot level that drifts up with a small carry per month to expiry."""
    days = pd.bdate_range(start, end)
    rng = np.random.default_rng(7)
    spot = 5_000 * np.cumprod(1 + rng.normal(0.0003, 0.01, len(days)))
    out: dict[str, pd.Series] = {}
    for s in symbols:
        last = EXPIRIES[s]
        first = last - timedelta(days=200)
        values = []
        for d, level in zip(days, spot, strict=True):
            if first <= d.date() <= last:
                months = (last - d.date()).days / 30.0
                values.append(level * (1 + 0.003 * months))
            else:
                values.append(np.nan)
        out[s] = pd.Series(values, index=days)
    return pd.DataFrame(out)
