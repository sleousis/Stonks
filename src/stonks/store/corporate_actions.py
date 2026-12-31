"""Corporate-action provider over the lake's ``stock_splits`` and
``dividends`` tables (one query per ``load``)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, cast

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.core.corporate_actions import (
    CorporateAction,
    CorporateActions,
    Dividend,
    Split,
)
from stonks.core.text import capped
from stonks.features.price_adjustment import later_split_ratio
from stonks.fx.units import price_scales, quote_scale

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake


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


def dividends_in_major(lake: Any, actions: CorporateActions) -> CorporateActions:
    """``actions`` with each dividend in the major currency unit (pounds, not
    pence), the unit simulated and real cash is kept in."""
    paying = [
        t for t, evs in actions.by_ticker.items() if any(isinstance(e, Dividend) for e in evs)
    ]
    if not paying or not hasattr(lake, "sql"):
        return actions
    scales = price_scales(lake, paying)
    # a dividend that names its own currency is in that one, not the quote's
    named = {
        (r.ticker, pd.Timestamp(r.ex_date).date()): quote_scale(r.currency)
        for r in lake.sql(
            "SELECT ticker, ex_date, currency FROM dividends"
            " WHERE ticker = ANY(?) AND currency IS NOT NULL",
            [paying],
        ).itertuples(index=False)
    }
    return CorporateActions.from_events(
        replace(e, amount=e.amount * named.get((e.ticker, e.ex_date), scales.get(e.ticker, 1.0)))
        if isinstance(e, Dividend)
        else e
        for events in actions.by_ticker.values()
        for e in events
    )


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


#: Two vendors can date one event a day or two apart, over a weekend up to
#: four. Within this many days and this close in value it is one event.
SAME_EVENT_DAYS = 4
SAME_EVENT_TOLERANCE = 0.01


def new_events[R](
    rows: Sequence[R],
    known: Mapping[date, float],
    *,
    day: Callable[[R], date],
    value: Callable[[R], float],
    correct_known: bool = False,
) -> tuple[R, ...]:
    """The events of one ticker and kind in ``rows`` that are not ``known``
    yet (ex-date to value): what the lake lacks, or a book has not handled.

    An event known under a neighbouring date that ``rows`` does not list is
    the same event as another vendor dates it, so it is left out. Taken
    twice, one split would multiply the shares twice. With ``correct_known``
    an event known on its own date is kept, so its value can be corrected."""
    listed = {day(r) for r in rows}
    elsewhere = [(d, v) for d, v in known.items() if d not in listed]

    def is_new(row: R) -> bool:
        if day(row) in known:
            return correct_known
        return not any(
            abs((day(row) - d).days) <= SAME_EVENT_DAYS
            and abs(value(row) - v) <= SAME_EVENT_TOLERANCE * v
            for d, v in elsewhere
        )

    return tuple(r for r in rows if is_new(r))


#: Longest stored reason for a failed fetch.
MAX_FAILURE_ERROR = 300


def record_actions_failure(lake: DuckDBLake, ticker: str, error: str, at: datetime) -> None:
    """Remember that ``ticker``'s splits and dividends could not be fetched
    at ``at`` (naive UTC). The next good fetch clears it (REQ-DATA-ADJ-6)."""
    lake.con.execute(
        "INSERT INTO corporate_action_failures VALUES (?, ?, ?)"
        " ON CONFLICT (ticker) DO UPDATE SET"
        " failed_at = EXCLUDED.failed_at, error = EXCLUDED.error",
        [ticker, at, capped(error, MAX_FAILURE_ERROR)],
    )


def clear_actions_failure(lake: DuckDBLake, ticker: str) -> None:
    """``ticker``'s splits and dividends were fetched: nothing to wait for."""
    lake.con.execute("DELETE FROM corporate_action_failures WHERE ticker = ?", [ticker])


def actions_failed_on(lake: DuckDBLake, ticker: str, day: date) -> bool:
    """Whether the last fetch of ``ticker``'s splits and dividends failed on
    ``day`` (UTC) and none worked since."""
    row = lake.con.execute(
        "SELECT 1 FROM corporate_action_failures WHERE ticker = ? AND CAST(failed_at AS DATE) = ?",
        [ticker, day],
    ).fetchone()
    return row is not None


def _optional_date(value: Any) -> date | None:
    """A frame cell as a date, ``None`` for NULL, NaN or NaT."""
    if value is None:
        return None
    stamp = pd.Timestamp(value)
    return stamp.date() if isinstance(stamp, pd.Timestamp) else None
