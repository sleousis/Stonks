"""Which index charts a person sees, and the figures of each."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

import pandas as pd
from pydantic import BaseModel, Field

from stonks.scheduling.calendar import EXCHANGE_CALENDARS
from stonks.today.settings import IndexSpec


class IndexLine(BaseModel):
    name: str
    ticker: str = Field(description="The stored series that is drawn.")
    stand_in: bool = Field(description="A fund that follows the index is drawn, not the index.")
    last: float
    change_pct: float = Field(description="Between the last two closes (0.012 = 1.2 %).")
    span_change_pct: float = Field(description="From the first close of the chart to the last.")
    first_day: date
    as_of: date
    closes: list[float] = Field(
        description="The closes of the chart, oldest first, rounded for drawing."
    )


def wanted_indices(specs: Sequence[IndexSpec], calendars: Sequence[str]) -> list[IndexSpec]:
    """``specs`` with those of the person's own exchanges (calendar names)
    first, each group in its configured order."""

    def rank(spec: IndexSpec) -> int:
        name = EXCHANGE_CALENDARS.get(spec.exchange.upper())
        return 0 if name in calendars else 1

    return sorted(specs, key=rank)


def index_lines(
    specs: Sequence[IndexSpec],
    closes: pd.DataFrame,
    *,
    sessions: int,
    limit: int,
    max_gap_days: int = 7,
) -> list[IndexLine]:
    """A line for each index with a stored series, at most ``limit``. The
    first of its tickers with two closes is drawn. One that stopped more than
    ``max_gap_days`` before the newest of them gives way to the next."""
    if closes.empty or limit <= 0:
        return []
    frame = closes[["ticker", "date", "close"]].dropna()
    frame = frame[frame["close"] > 0].sort_values(["ticker", "date"])
    wanted = {t for spec in specs for t in spec.tickers}
    series = {
        str(t): g for t, g in frame.groupby("ticker", sort=False) if t in wanted and len(g) >= 2
    }
    if not series:
        return []
    last = {t: pd.Timestamp(g["date"].iloc[-1]).date() for t, g in series.items()}
    edge = max(last.values()) - timedelta(days=max_gap_days)
    series = {t: g for t, g in series.items() if last[t] >= edge}
    out: list[IndexLine] = []
    for spec in specs:
        found = next(((i, t) for i, t in enumerate(spec.tickers) if t in series), None)
        if found is None:
            continue
        position, ticker = found
        group = series[ticker].tail(max(sessions, 2))
        values = [float(v) for v in group["close"]]
        out.append(
            IndexLine(
                name=spec.name,
                ticker=ticker,
                stand_in=position > 0,
                last=values[-1],
                change_pct=values[-1] / values[-2] - 1.0,
                span_change_pct=values[-1] / values[0] - 1.0,
                first_day=pd.Timestamp(group["date"].iloc[0]).date(),
                as_of=last[ticker],
                # Six digits draw the same line and keep the first screen light.
                closes=[float(f"{v:.6g}") for v in values],
            )
        )
        if len(out) == limit:
            break
    return out
