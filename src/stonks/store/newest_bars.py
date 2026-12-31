"""Reads that want only the newest daily bars of each ticker.

A Parquet lake keeps one file per ticker and year. A read of the last close
over ``prices_for`` opens every year ever stored to throw all but the last
away. :func:`read_newest` opens the years the wanted bars should be in, and
reads the whole history only of the tickers whose bars were not all there: a
holding that stopped trading long ago, a young listing. The rows are the same
either way.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import date, timedelta
from typing import Any

import duckdb
import pandas as pd

from stonks.frames import column, rows
from stonks.logging import get_logger
from stonks.store.bars import prices_relation

_log = get_logger("stonks.store.newest_bars")

#: Calendar days one daily bar takes on a market open five days a week, with
#: room for its holidays.
_DAYS_PER_BAR = 1.5
#: What even one bar gets: a long holiday, a listing that skipped a week.
_SPARE_DAYS = 15


def window_start(as_of: date, bars: int) -> date:
    """A day by which the last ``bars`` daily bars up to ``as_of`` of a
    ticker that trades should have begun."""
    return as_of - timedelta(days=math.ceil(bars * _DAYS_PER_BAR) + _SPARE_DAYS)


def read_between(
    lake: Any,
    tickers: Iterable[str],
    start: date,
    end: date,
    read: Callable[[str, list[str]], pd.DataFrame],
) -> pd.DataFrame:
    """``read(relation, tickers)`` for a query over the daily bars from
    ``start`` to ``end`` only (its own filters say so too): it opens the
    files of those years and no other."""
    names = sorted({str(t) for t in tickers})
    if names and _indexed(lake):
        try:
            return read(lake.prices_window(names, start, end), names)
        except duckdb.IOException as exc:  # the index names a file the disk lost
            _log.warning("newest_bars.window_read_failed", error=str(exc))
    return read(prices_relation(lake, names), names)


def _indexed(lake: Any) -> bool:
    """Whether ``lake`` can name the files of some years: a Parquet lake
    with a complete index. Any other reads all bars in one relation."""
    ready = getattr(lake, "bar_series_ready", None)
    return callable(ready) and bool(ready())


def read_newest(
    lake: Any,
    tickers: Iterable[str],
    as_of: date,
    read: Callable[[str, list[str]], pd.DataFrame],
    *,
    bars: int = 1,
    needs: Sequence[str] = (),
) -> pd.DataFrame:
    """``read(relation, tickers)`` for a query that takes the newest ``bars``
    daily bars of each ticker up to ``as_of`` from ``relation`` (the columns
    of the ``prices`` view). The query keeps its own ticker and date filters
    and returns a ``ticker`` column.

    A ticker counts as found when the query gave at least ``bars`` rows for
    it, with a value in every column of ``needs`` (an aggregate such as
    ``arg_max`` skips empty values, so an empty one may exist further back).
    The rest are read again over their whole history."""
    names = sorted({str(t) for t in tickers})
    near = read_between(lake, names, window_start(as_of, bars), as_of, read)
    if not names or not _indexed(lake):
        return near
    whole = near.dropna(subset=list(needs)) if needs else near
    counts = Counter(column(whole, "ticker"))
    found = {ticker for ticker, rows_found in counts.items() if rows_found >= bars}
    rest = [t for t in names if t not in found]
    if not rest:
        return near
    further = read(prices_relation(lake, rest), rest)
    kept = rows(near, column(near, "ticker").isin(list(found)))
    if kept.empty:
        return further
    return kept if further.empty else pd.concat([kept, further], ignore_index=True)
