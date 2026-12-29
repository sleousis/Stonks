"""Stream writes through the app's write lane (REQ-ADV-STREAM-13).

DuckDB takes one writing process per lake file. While ``stonks serve`` holds
the lake, the stream runs inside the app (``[streaming] run_in_app``) and
every write it makes goes through the app's ``lake_write`` lane, the queue
every ingest, backfill and backup uses, so a stream write never overlaps
another one.

:class:`LaneBarSink` is the :class:`~stonks.streaming.writer.BarSink` for
that: each upsert or delete opens the lake inside the lane and closes it
after. :func:`lane_quarantine` and :class:`LaneBackfiller` do the same for
the quality checks' quarantine and the REST gap backfill.

``run`` is the lane: it takes a function, runs it on the lane's worker and
returns its result (``JobRunner.run_in_lane`` bound to ``lake_write``). A
lane that stays busy raises, and the writer keeps its bars for a later
flush. Both sinks say ``waits = True``: a call can block while the lane is
held, so the stream runner makes it beside the tick loop.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar, cast

import pandas as pd

from stonks.core.interval import Interval
from stonks.ingest.quality import quarantine_bars
from stonks.store.bar_writes import stream_tag

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake

#: Runs a function on the write lane and returns its result.
LaneRun = Callable[[Callable[[], Any]], Any]
#: Opens the lake for one write (``AppContext.lake``).
OpenLake = Callable[[], AbstractContextManager["DuckDBLake"]]


class LaneBarSink:
    waits: ClassVar[bool] = True

    def __init__(self, run: LaneRun, open_lake: OpenLake) -> None:
        self._run = run
        self._open = open_lake
        self.writes = 0

    def upsert(self, frame: pd.DataFrame) -> int:
        def write() -> int:
            with self._open() as lake, stream_tag(lake.bar_store):
                return lake.bar_store.upsert(frame)

        out = cast(int, self._run(write))
        self.writes += 1
        return out

    def delete(self, ticker: str, interval: Interval, timestamps: Iterable[Any]) -> int:
        stamps = list(timestamps)

        def remove() -> int:
            with self._open() as lake:
                return lake.bar_store.delete(ticker, interval, stamps)

        return cast(int, self._run(remove))


def lane_quarantine(
    run: LaneRun, open_lake: OpenLake, *, source: str = "stream"
) -> Callable[[pd.DataFrame, Interval], int]:
    """A quarantine sink for :class:`~stonks.streaming.quality.StreamQualityGate`
    that appends to ``quarantined_bars`` through the lane."""

    def sink(rows: pd.DataFrame, interval: Interval) -> int:
        src = str(rows["source"].iloc[0]) if "source" in rows and len(rows) else source

        def write() -> int:
            with open_lake() as lake:
                return quarantine_bars(lake, rows, run_id=None, interval=interval, source=src)

        return cast(int, run(write))

    return sink


class LaneBackfiller:
    """Fills a stream gap through the REST intraday ingest, on the lane.
    ``build`` makes the :class:`~stonks.streaming.runner.Backfiller` for an
    open lake (``PipelineBackfiller`` over the app's ingest pipeline)."""

    waits: ClassVar[bool] = True

    def __init__(self, run: LaneRun, open_lake: OpenLake, build: Callable[[DuckDBLake], Any]):
        self._run = run
        self._open = open_lake
        self._build = build

    def backfill(self, tickers: Sequence[str], start: datetime, end: datetime) -> int:
        def fill() -> int:
            with self._open() as lake:
                return int(self._build(lake).backfill(tickers, start, end))

        return cast(int, self._run(fill))

    def covered(self, tickers: Sequence[str], last: datetime) -> set[str]:
        """The tickers the vendor's bars really reach (a read, off the lane)."""
        with self._open() as lake:
            return set(self._build(lake).covered(tickers, last))
