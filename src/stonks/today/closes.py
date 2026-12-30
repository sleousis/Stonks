"""Stored closes, ready to measure."""

from __future__ import annotations

from datetime import date
from typing import cast

import pandas as pd


def usable_closes(closes: pd.DataFrame) -> pd.DataFrame:
    """``ticker``, ``date`` and ``close`` of every row with a price above
    zero, each ticker oldest first."""
    frame = cast(pd.DataFrame, closes[["ticker", "date", "close"]]).dropna()
    priced = cast(pd.DataFrame, frame[frame["close"] > 0])
    return priced.sort_values(by=["ticker", "date"])


def day_of(value: object) -> date:
    """The calendar day of one stored ``date``. Rows without one are dropped
    before, so it is never missing."""
    return cast(date, pd.Timestamp(value).date())  # type: ignore[arg-type]
