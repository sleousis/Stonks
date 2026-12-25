"""Seeded bars for the benchmark: the same numbers on every machine.

Each ticker is a random walk from :data:`cases.SEED` and its own index, so
a scaled case holds the first tickers and bars of the full one. Opens sit
near the previous close, highs and lows wrap both. Stamps are naive UTC:
daily bars at midnight on weekdays, minute bars from 14:30 for 390
minutes on weekdays.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from tools.engine_bench.cases import SEED, Case

_LAST_DAY = date(2026, 9, 25)
_SESSION_MINUTES = 390
_OPEN = timedelta(hours=14, minutes=30)


def ticker_names(n: int) -> list[str]:
    return [f"T{i:04d}.US" for i in range(n)]


def stamps(case: Case) -> pd.DatetimeIndex:
    if case.interval == "1d":
        return pd.bdate_range(end=_LAST_DAY, periods=case.bars)
    sessions = -(-case.bars // _SESSION_MINUTES)
    days = pd.bdate_range(end=_LAST_DAY, periods=sessions)
    minutes = [
        datetime.combine(d.date(), datetime.min.time()) + _OPEN + timedelta(minutes=m)
        for d in days
        for m in range(_SESSION_MINUTES)
    ]
    return pd.DatetimeIndex(minutes[-case.bars :])


def ticker_bars(case: Case, index: int, when: pd.DatetimeIndex) -> pd.DataFrame:
    """One ticker's bars, from its own seed."""
    rng = np.random.default_rng([SEED, index])
    sigma = 0.015 if case.interval == "1d" else 0.0008
    close = 50.0 * np.exp(np.cumsum(rng.normal(0.0001, sigma, len(when))))
    gap = rng.normal(0.0, sigma / 4, len(when))
    opens = np.concatenate([[close[0]], close[:-1]]) * np.exp(gap)
    return pd.DataFrame(
        {
            "timestamp": when,
            "open": opens,
            "high": np.maximum(opens, close) * 1.002,
            "low": np.minimum(opens, close) * 0.998,
            "close": close,
            "volume": 1_000_000.0,
        }
    )


def write_bars(case: Case, folder: Path) -> Path:
    """Every ticker's bars in one CSV file (``ticker`` column first, floats
    written in full so they read back bit for bit), the input each engine
    converts to its own format."""
    folder.mkdir(parents=True, exist_ok=True)
    when = stamps(case)
    frames = []
    for i, ticker in enumerate(ticker_names(case.tickers)):
        frame = ticker_bars(case, i, when)
        frame.insert(0, "ticker", ticker)
        frames.append(frame)
    path = folder / f"{case.id}.csv"
    pd.concat(frames, ignore_index=True).to_csv(path, index=False)
    return path


def read_bars(path: Path) -> dict[str, pd.DataFrame]:
    frame = pd.read_csv(path, parse_dates=["timestamp"])
    return {
        str(t): g.drop(columns=["ticker"]).reset_index(drop=True)
        for t, g in frame.groupby("ticker", sort=True)
    }
