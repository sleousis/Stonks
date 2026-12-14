"""Who last wrote each bar series (lake migration 031, REQ-DATA-STORE-13).

Every upsert of a lake's bar store reports here, whichever code made it:
the ingest pipeline, the live stream, an aggregation or a released
quarantine row. One ``bar_series_writes`` row per (ticker, interval,
source) holds the first and last bar that source has written and its
latest ingest run. The row with the newest ``written_at`` is the series'
last writer, so after a fallback the series itself says its bars came from
the fallback source.

The writer names itself with :func:`write_tag` (``DuckDBLake.upsert_bars``
and its ``revision_tag`` do it for an ingest run). A write with no tag is
recorded as :data:`UNKNOWN_SOURCE`, so an older claim never stands for bars
another writer replaced.

Parquet files are written at once, outside any lake transaction. On that
store the row is written on its own cursor, so it follows the files even
when the caller's transaction rolls back. On the DuckDB table it is written
in the caller's transaction, with the bars.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any

import duckdb
import pandas as pd

from stonks.store.duck import registered

TABLE = "bar_series_writes"
#: The source of a write that did not name one.
UNKNOWN_SOURCE = "unknown"
#: The source of bars built from live ticks.
STREAM_SOURCE = "stream"
_RETRIES = 5
#: Up to this many series per write are recorded by key lookups, which stay
#: fast however large the table grows. A bulk day goes in as one set.
_POINT_LIMIT = 32

#: ``(source, ingest run id)`` of the write in progress.
WriteTag = tuple[str | None, int | None]
#: Hears about each upserted frame (``ticker, interval, timestamp``) and its tag.
WriteSink = Callable[[pd.DataFrame, WriteTag], None]

_UPSERT = f"""
    INSERT INTO {TABLE} (ticker, interval, source, run_id, first_bar, last_bar, written_at)
    SELECT ticker, interval, ?, ?, first_bar, last_bar, ? FROM _bar_writes_in
    ON CONFLICT (ticker, interval, source) DO UPDATE SET
        run_id = EXCLUDED.run_id,
        first_bar = LEAST({TABLE}.first_bar, EXCLUDED.first_bar),
        last_bar = GREATEST({TABLE}.last_bar, EXCLUDED.last_bar),
        written_at = EXCLUDED.written_at
"""
_UPDATE = f"""
    UPDATE {TABLE} SET run_id = ?, first_bar = LEAST(first_bar, ?),
        last_bar = GREATEST(last_bar, ?), written_at = ?
     WHERE ticker = ? AND interval = ? AND source = ?
"""


@contextmanager
def write_tag(store: Any, source: str | None, run_id: int | None = None) -> Iterator[None]:
    """Name ``source`` (and ``run_id``) as the writer of every upsert into
    ``store`` inside the block. A sink that keeps no provenance is left
    alone."""
    if not hasattr(store, "write_tag"):
        yield
        return
    before = store.write_tag
    store.write_tag = (source, run_id)
    try:
        yield
    finally:
        store.write_tag = before


def record(
    con: duckdb.DuckDBPyConnection, frame: pd.DataFrame, tag: WriteTag, *, own_transaction: bool
) -> None:
    """Record that ``tag`` wrote the bars of ``frame``. ``own_transaction``:
    on a cursor of its own, retried when another connection wrote the same
    row at that moment."""
    if frame.empty:
        return
    keys = pd.DataFrame(
        {
            "ticker": frame["ticker"].astype(str).to_numpy(),
            "interval": frame["interval"].astype(str).to_numpy(),
            "timestamp": pd.to_datetime(frame["timestamp"]).to_numpy(),
        }
    )
    spans = keys.groupby(["ticker", "interval"], as_index=False, sort=False).agg(
        first_bar=("timestamp", "min"), last_bar=("timestamp", "max")
    )
    stamp = datetime.now(UTC).replace(tzinfo=None)
    if not own_transaction:
        _write(con, spans, tag, stamp)
        return
    cur = con.cursor()
    try:
        for attempt in range(_RETRIES):
            try:
                _write(cur, spans, tag, stamp)
                return
            except (duckdb.TransactionException, duckdb.ConstraintException):
                if attempt == _RETRIES - 1:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        cur.close()


def _write(
    con: duckdb.DuckDBPyConnection, spans: pd.DataFrame, tag: WriteTag, stamp: datetime
) -> None:
    source, run_id = tag[0] or UNKNOWN_SOURCE, tag[1]
    if len(spans) > _POINT_LIMIT:
        with registered(con, "_bar_writes_in", spans):
            con.execute(_UPSERT, [source, run_id, stamp])
        return
    for ticker, interval, first_bar, last_bar in spans.itertuples(index=False, name=None):
        first, last = first_bar.to_pydatetime(), last_bar.to_pydatetime()
        changed = con.execute(_UPDATE, [run_id, first, last, stamp, ticker, interval, source])
        row = changed.fetchone()
        if row is None or not row[0]:
            con.execute(
                f"INSERT INTO {TABLE} VALUES (?, ?, ?, ?, ?, ?, ?)",
                [ticker, interval, source, run_id, first, last, stamp],
            )


def writes(con: duckdb.DuckDBPyConnection, tickers: list[str]) -> pd.DataFrame:
    """Every source that wrote a series of ``tickers``, newest write first
    within a series."""
    return con.execute(
        f"SELECT * FROM {TABLE} WHERE ticker = ANY(?)"
        " ORDER BY ticker, interval, written_at DESC, source",
        [tickers],
    ).fetchdf()


def last_writes(con: duckdb.DuckDBPyConnection, tickers: list[str]) -> pd.DataFrame:
    """The last writer of each series of ``tickers``: ``ticker, interval,
    source, run_id, written_at``."""
    return con.execute(
        f"SELECT ticker, interval, source, run_id, written_at FROM {TABLE} WHERE ticker = ANY(?)"
        " QUALIFY row_number() OVER (PARTITION BY ticker, interval"
        " ORDER BY written_at DESC, source) = 1 ORDER BY ticker, interval",
        [tickers],
    ).fetchdf()


def newest_by_market(con: duckdb.DuckDBPyConnection, sources: list[str]) -> dict[str, date]:
    """Per market (what follows the last dot of a ticker), the day of the
    newest daily bar any of ``sources`` wrote."""
    rows = con.execute(
        "SELECT upper(regexp_extract(ticker, '[^.]+$')) AS market, CAST(max(last_bar) AS DATE)"
        f" FROM {TABLE} WHERE interval = '1d' AND source = ANY(?) AND contains(ticker, '.')"
        " GROUP BY 1",
        [sources],
    ).fetchall()
    return {str(market): day for market, day in rows}
