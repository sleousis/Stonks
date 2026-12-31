"""Bars of a throwaway in-memory lake, behind the ``BarStore`` seam.

The lab's MCPT, vs_random and stress tests backtest a strategy on many
modified copies of the universe's bars. Each copy is a sample: the bars
change, every other table stays the same. :class:`ScratchBarStore` keeps
the bars in the lake's own ``bars`` table like
:class:`~stonks.store.bars.DuckDBTableBarStore`, with two differences:

- No revision log and no write records. A sample's bars are not data
  anyone ingested, so ``bar_revisions`` and ``bar_series_writes`` (P12
  bookkeeping of the real lake) stay empty.
- :meth:`ScratchBarStore.replace` swaps every bar at once: one delete, one
  bulk insert of all tickers, and one statement per coarser interval that
  rebuilds its bars for every ticker together. The stored rows are the
  ones a per-ticker ``upsert_bars`` and ``aggregate_bars`` would write.

Never use it for a lake people read: it is for scratch lakes only
(``stonks.lab.scratch_lake``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

import pandas as pd

from stonks.core.interval import Interval
from stonks.store.bars import BAR_COLUMNS, BAR_KEY, BarBackend, DuckDBTableBarStore


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def aggregate_all_sql(source: Interval, target: Interval) -> str:
    """Every ticker's ``target`` bars built from its stored ``source`` bars,
    with the same buckets and OHLCV rules as ``bars._aggregate_sql`` (open
    first, close last, high max, low min, volume sum, ``adj_close`` last)."""
    return f"""
        SELECT ticker, bucket AS timestamp, {_lit(target.code)} AS interval,
               open, high, low, close, adj_close, volume
          FROM (
            SELECT ticker,
                   time_bucket({target.duckdb_interval}, timestamp) AS bucket,
                   arg_min(open, timestamp) AS open,
                   max(high) AS high,
                   min(low) AS low,
                   arg_max(close, timestamp) AS close,
                   arg_max(adj_close, timestamp) AS adj_close,
                   sum(volume) AS volume
              FROM bars
             WHERE interval = {_lit(source.code)}
             GROUP BY ticker, bucket
          )
    """


class ScratchBarStore(DuckDBTableBarStore):
    """The ``bars`` table of a scratch lake: no revisions, no write records,
    and a bulk :meth:`replace` of every bar."""

    backend: ClassVar[BarBackend] = "duckdb"

    def upsert(self, frame: pd.DataFrame) -> int:
        """Last-write-wins upsert, as the table store, without the revision
        log or the write record."""
        return self._lake._upsert(
            frame, table="bars", cols=BAR_COLUMNS, pk=BAR_KEY, nulls_overwrite=True
        )

    def replace(
        self, frame: pd.DataFrame, interval: Interval, coarser: Sequence[Interval] = ()
    ) -> int:
        """Drop every stored bar, store ``frame`` (columns ``ticker,
        timestamp, open, high, low, close, adj_close, volume``) as
        ``interval`` bars, and rebuild each ``coarser`` interval from them.
        Returns the number of ``interval`` rows given."""
        for target in coarser:
            if target.seconds <= interval.seconds:
                raise ValueError(
                    f"target interval {target.code} must be coarser than source {interval.code}"
                )
        con = self._lake.con
        with self._lake.transaction():
            con.execute("DELETE FROM bars")
            if frame.empty:
                return 0
            rows = frame.copy()
            rows["interval"] = interval.code
            self.upsert(rows.loc[:, list(BAR_COLUMNS)])
            for target in coarser:
                con.execute(
                    f"INSERT INTO bars ({', '.join(BAR_COLUMNS)}) "
                    + aggregate_all_sql(interval, target)
                )
        return len(frame)
