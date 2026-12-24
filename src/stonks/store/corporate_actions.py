"""Corporate-action provider over the lake's ``stock_splits`` and
``dividends`` tables (one query per ``load``)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any, cast

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.core.corporate_actions import (
    CorporateAction,
    CorporateActions,
    Dividend,
    Split,
)
from stonks.features.price_adjustment import later_split_ratio


class LakeCorporateActions:
    """:class:`~stonks.core.corporate_actions.CorporateActionsProvider`
    reading the lake. A lake without ``get_corporate_actions`` (a test
    double, a bars-only store) yields no events."""

    def __init__(self, lake: Any) -> None:
        self._lake = lake

    def load(self, tickers: Sequence[str]) -> CorporateActions:
        reader = getattr(self._lake, "get_corporate_actions", None)
        if reader is None or not tickers:
            return CorporateActions()
        return actions_from_frame(reader(list(tickers)))


def actions_from_frame(df: pd.DataFrame | None) -> CorporateActions:
    """Typed events from a ``ticker, ex_date, kind, value`` frame, with an
    optional ``declaration_date`` column for dividends."""
    if df is None or df.empty:
        return CorporateActions()
    events: list[CorporateAction] = []
    row: Any
    for row in df.itertuples(index=False):
        ex_date = cast(date, pd.Timestamp(row.ex_date).date())
        value = float(row.value)
        if row.kind == "split" and value > 0 and value != 1.0:
            events.append(Split(row.ticker, ex_date, value))
        elif row.kind == "dividend" and value > 0:
            declared_on = _optional_date(getattr(row, "declaration_date", None))
            events.append(Dividend(row.ticker, ex_date, value, declared_on=declared_on))
    return CorporateActions.from_events(events)


def volume_in_todays_shares(
    lake: Any, ticker: str, bars: pd.DataFrame, days: pd.Series
) -> pd.DataFrame:
    """``ticker``'s ``bars`` (on ``days``) with their as-traded volume
    restated for the stored splits since, to show next to adjusted prices."""
    actions = LakeCorporateActions(lake).load([ticker]).for_ticker(ticker)
    ratio = later_split_ratio(pd.DatetimeIndex(days).date, actions, until=today(SYSTEM_CLOCK))
    if (ratio == 1.0).all():
        return bars
    return bars.assign(volume=pd.to_numeric(bars["volume"], errors="coerce") * ratio)


def _optional_date(value: Any) -> date | None:
    """A frame cell as a date, ``None`` for NULL, NaN or NaT."""
    if value is None:
        return None
    stamp = pd.Timestamp(value)
    return stamp.date() if isinstance(stamp, pd.Timestamp) else None
