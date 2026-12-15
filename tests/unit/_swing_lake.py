"""Small synthetic lakes for the ``investments_swing`` playbook context
tests (tests/unit/test_swing_*.py of the CONTEXT lane)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession

DATES = pd.bdate_range("2024-01-01", "2025-06-30")
AS_OF = date(2025, 6, 30)  # a Monday, the last bar
N = len(DATES)


def frame(
    ticker: str,
    closes: np.ndarray,
    dates: pd.DatetimeIndex = DATES,
    volume: float | np.ndarray = 1_000_000,
    spread: float = 0.01,
) -> pd.DataFrame:
    closes = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": [d.date() for d in dates],
            "open": closes,
            "high": closes * (1 + spread),
            "low": closes * (1 - spread),
            "close": closes,
            "adj_close": closes,
            "volume": volume,
        }
    )


def trend(daily: float, n: int = N, start: float = 100.0) -> np.ndarray:
    return start * np.exp(daily * np.arange(n))


def new_lake(path: Path, series: dict[str, np.ndarray] | None = None) -> DuckDBLake:
    lake = DuckDBLake(path / "lake.duckdb")
    lake.migrate()
    if series:
        lake.upsert_prices(pd.concat([frame(t, c) for t, c in series.items()], ignore_index=True))
    return lake


def lake_factory(tmp_path: Path) -> Iterator:
    made: list[DuckDBLake] = []

    def make(series: dict[str, np.ndarray] | None = None) -> DuckDBLake:
        path = tmp_path / f"l{len(made)}"
        path.mkdir()
        lake = new_lake(path, series)
        made.append(lake)
        return lake

    yield make
    for lake in made:
        lake.close()


def report(
    ticker: str,
    day: date,
    timing: str | None = "before",
    actual: float | None = None,
    estimate: float | None = 1.0,
    period_end: date | None = None,
) -> dict:
    return {
        "ticker": ticker,
        "period_end": period_end or day - timedelta(days=30),
        "report_date": day,
        "before_after_market": timing,
        "currency": "USD",
        "eps_estimate": estimate,
        "eps_actual": actual,
        "eps_difference": None,
        "surprise_percent": None,
        "source": "t",
        "updated_at": datetime(2026, 1, 1),
    }


def insert_reports(lake: DuckDBLake, rows: list[dict]) -> None:
    frame_ = pd.DataFrame(rows)
    lake.con.register("_e", frame_)
    lake.con.execute("INSERT INTO earnings_calendar BY NAME SELECT * FROM _e")
    lake.con.unregister("_e")


def view(lake: DuckDBLake, day: date) -> object:
    stamp = datetime.combine(day, datetime.min.time())
    return PitSession(lake).at(stamp, decision_interval=Interval.DAY_1)
