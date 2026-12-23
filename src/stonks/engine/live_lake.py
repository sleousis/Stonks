"""The lake an engine inside the app reads (REQ-LEAD-INTRA-2).

The engine decides seconds after a bar closes, so it cannot wait for the
app's ``lake_write`` lane, which a backfill or a backup may hold for
minutes. It gets its own in-memory lake: a copy, for its tickers, of
everything a strategy or a limit reads, taken when it starts, plus every
bar it builds from then on. The app's stream stores the same bars in the
real lake on its own.

:func:`seed_bars` fills the session so far: the lake may lack the last
minutes (they wait for the lane), so the bars the stream closed since it
started come on top.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime, time, timedelta

import pandas as pd

from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.lab.lake_copy import copy_universe_lake
from stonks.logging import get_logger
from stonks.store.bar_writes import STREAM_SOURCE, write_tag
from stonks.store.lake import DuckDBLake
from stonks.store.scratch_bars import ScratchBarStore
from stonks.streaming.writer import bars_frame

_log = get_logger("stonks.engine.live_lake")

#: Calendar days of history copied: minute bars for the usual volume of 20
#: sessions and a strategy's opening ranges, daily bars for three years.
INTRADAY_DAYS = 60
DAILY_DAYS = 3 * 366

#: Bookkeeping of the real lake, never read by a decision.
_SKIP = (
    "bars",
    "bar_revisions",
    "bar_series_writes",
    "bar_fetch_ranges",
    "quarantined_bars",
    "lake_settings",
)


def engine_lake(source: DuckDBLake, tickers: Sequence[str], session: date) -> DuckDBLake:
    """The copy for ``tickers`` as it stands now. The caller closes it."""
    names = list(dict.fromkeys(tickers))
    lake = copy_universe_lake(source, names, skip_tables=_SKIP)
    try:
        lake.use_bar_store(ScratchBarStore(lake))
        start = datetime.combine(session, time())
        until = start + timedelta(days=1)
        for code in _intervals(source, names):
            interval = Interval.parse(code)
            daily = interval == Interval.DAY_1
            since = start - timedelta(days=DAILY_DAYS if daily else INTRADAY_DAYS)
            frames = [source.get_bars(t, interval, since, until) for t in names]
            frames = [f for f in frames if not f.empty]
            if not frames:
                continue
            frame = pd.concat(frames, ignore_index=True)
            if daily:
                # today's daily bar does not exist while the session runs
                frame = frame[pd.to_datetime(frame["timestamp"]) < start]
            if not frame.empty:
                lake.upsert_bars(frame, interval=interval)
        return lake
    except BaseException:
        lake.close()
        raise


def _intervals(source: DuckDBLake, tickers: Sequence[str]) -> list[str]:
    if not tickers:
        return []
    rows = source.con.execute(
        f"SELECT DISTINCT interval FROM {source.bars_for(tickers)} ORDER BY interval"
    ).fetchall()
    return [str(r[0]) for r in rows]


def seed_bars(lake: DuckDBLake, bars: Iterable[StreamBar]) -> int:
    """Put bars the stream closed itself into an engine's lake."""
    by_interval: dict[Interval, list[StreamBar]] = {}
    for bar in bars:
        if not bar.delayed:
            by_interval.setdefault(bar.interval, []).append(bar)
    for interval, rows in by_interval.items():
        with write_tag(lake.bar_store, STREAM_SOURCE):
            lake.bar_store.upsert(bars_frame(rows, interval))
    return sum(len(rows) for rows in by_interval.values())
