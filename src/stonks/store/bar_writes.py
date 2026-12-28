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

A writer that knows its bars hold volume as traded says so in the tag
(migration 042). The row takes the label only from a write that covers every
bar it has to speak for: the bars of the row, and for a new row the bars the
series held before, unless those are known already. So a top-up never vouches
for the older bars behind it. A write that says nothing takes the label off.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import date, datetime
from typing import Any, NamedTuple

import duckdb
import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.corporate_actions import VolumeBasis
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


class WriteTag(NamedTuple):
    """Who writes the bars in progress. ``volume_basis``: the basis every bar
    of the write is known to be on (``None``: the writer cannot say)."""

    source: str | None = None
    run_id: int | None = None
    volume_basis: VolumeBasis | None = None


#: The first and last stored bar of a series (``None``: no bars).
StoredSpan = Callable[[str, str], tuple[datetime, datetime] | None]
#: Hears about each upserted frame (``ticker, interval, timestamp``) and its tag.
WriteSink = Callable[[pd.DataFrame, WriteTag], None]

_COLUMNS = "ticker, interval, source, run_id, first_bar, last_bar, written_at, volume_basis"
_UPSERT = f"""
    INSERT INTO {TABLE} ({_COLUMNS})
    SELECT ticker, interval, ?, ?, first_bar, last_bar, ?, NULL FROM _bar_writes_in
    ON CONFLICT (ticker, interval, source) DO UPDATE SET
        run_id = EXCLUDED.run_id,
        first_bar = LEAST({TABLE}.first_bar, EXCLUDED.first_bar),
        last_bar = GREATEST({TABLE}.last_bar, EXCLUDED.last_bar),
        written_at = EXCLUDED.written_at,
        volume_basis = CASE WHEN ? THEN {TABLE}.volume_basis END
"""
_UPDATE = f"""
    UPDATE {TABLE} SET run_id = ?, first_bar = LEAST(first_bar, ?),
        last_bar = GREATEST(last_bar, ?), written_at = ?,
        volume_basis = CASE WHEN NOT ? THEN NULL
                            WHEN ? <= first_bar AND ? >= last_bar THEN ?
                            ELSE volume_basis END
     WHERE ticker = ? AND interval = ? AND source = ?
"""


@contextmanager
def write_tag(
    store: Any,
    source: str | None,
    run_id: int | None = None,
    volume_basis: VolumeBasis | None = None,
) -> Iterator[None]:
    """Name ``source`` (and ``run_id``) as the writer of every upsert into
    ``store`` inside the block, and the basis its volume is on. A sink that
    keeps no provenance is left alone."""
    if not hasattr(store, "write_tag"):
        yield
        return
    before = store.write_tag
    store.write_tag = WriteTag(source, run_id, volume_basis)
    try:
        yield
    finally:
        store.write_tag = before


def stream_tag(store: Any) -> AbstractContextManager[None]:
    """:func:`write_tag` of the live stream, whose bars are built from the
    trades themselves."""
    return write_tag(store, STREAM_SOURCE, volume_basis="as_traded")


def record(
    con: duckdb.DuckDBPyConnection,
    frame: pd.DataFrame,
    tag: WriteTag,
    *,
    own_transaction: bool,
    stored_span: StoredSpan = lambda ticker, interval: None,
) -> None:
    """Record that ``tag`` wrote the bars of ``frame``. ``own_transaction``:
    on a cursor of its own, retried when another connection wrote the same
    row at that moment. ``stored_span`` is asked when a series gets a new
    row, to see whether it holds bars the write does not cover."""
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
    stamp = SYSTEM_CLOCK.now().replace(tzinfo=None)
    if not own_transaction:
        _write(con, spans, tag, stamp, stored_span)
        return
    cur = con.cursor()
    try:
        for attempt in range(_RETRIES):
            try:
                _write(cur, spans, tag, stamp, stored_span)
                return
            except (duckdb.TransactionException, duckdb.ConstraintException):
                if attempt == _RETRIES - 1:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        cur.close()


def _write(
    con: duckdb.DuckDBPyConnection,
    spans: pd.DataFrame,
    tag: WriteTag,
    stamp: datetime,
    stored_span: StoredSpan,
) -> None:
    source, run_id = tag.source or UNKNOWN_SOURCE, tag.run_id
    if len(spans) > _POINT_LIMIT:
        with registered(con, "_bar_writes_in", spans):
            # a set of new rows claims no volume basis: nobody looked at each
            con.execute(_UPSERT, [source, run_id, stamp, tag.volume_basis is not None])
        return
    for ticker, interval, first_bar, last_bar in spans.itertuples(index=False, name=None):
        first, last = first_bar.to_pydatetime(), last_bar.to_pydatetime()
        basis = tag.volume_basis
        label = [basis is not None, first, last, basis]
        changed = con.execute(
            _UPDATE, [run_id, first, last, stamp, *label, ticker, interval, source]
        )
        row = changed.fetchone()
        if row is None or not row[0]:
            held = stored_span(ticker, interval) if basis is not None else None
            if held is not None and (first > held[0] or last < held[1]):
                known = known_from(con, [ticker], interval).get(ticker)
                if known is None or known > held[0]:
                    basis = None  # bars nobody vouched for
            con.execute(
                f"INSERT INTO {TABLE} ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [ticker, interval, source, run_id, first, last, stamp, basis],
            )


def label_series(
    con: duckdb.DuckDBPyConnection,
    ticker: str,
    interval: str,
    first: datetime,
    last: datetime,
    basis: VolumeBasis | None,
) -> None:
    """Label a whole stored series, ``first`` to ``last``, after its bars were
    checked (``None`` takes the label off). Bars stored before migration 031
    have no writer on record, so they get a row of :data:`UNKNOWN_SOURCE` as
    old as the oldest known write."""
    con.execute(
        f"UPDATE {TABLE} SET volume_basis = ? WHERE ticker = ? AND interval = ?",
        [basis, ticker, interval],
    )
    row = con.execute(
        f"SELECT MIN(first_bar), MIN(written_at) FROM {TABLE} WHERE ticker = ? AND interval = ?",
        [ticker, interval],
    ).fetchone()
    known, written_at = row or (None, None)
    if basis is None or (known is not None and known <= first):
        return
    stamp = written_at or SYSTEM_CLOCK.now().replace(tzinfo=None)
    con.execute(
        f"INSERT INTO {TABLE} ({_COLUMNS}) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)"
        " ON CONFLICT (ticker, interval, source) DO UPDATE SET"
        " first_bar = EXCLUDED.first_bar, volume_basis = EXCLUDED.volume_basis",
        [ticker, interval, UNKNOWN_SOURCE, first, last, stamp, basis],
    )


def known_from(
    con: duckdb.DuckDBPyConnection, tickers: list[str], interval: str
) -> dict[str, datetime]:
    """The first bar on record of each series of ``tickers`` all of whose
    writers stored volume as traded. A series with older bars than that holds
    some nobody vouched for. A lake before migration 042 knows none."""
    if "volume_basis" not in {r[0] for r in con.execute(f"DESCRIBE {TABLE}").fetchall()}:
        return {}
    rows = con.execute(
        f"SELECT ticker, MIN(first_bar) FROM {TABLE} WHERE interval = ? AND ticker = ANY(?)"
        " GROUP BY ticker HAVING bool_and(volume_basis IS NOT DISTINCT FROM 'as_traded')",
        [interval, tickers],
    ).fetchall()
    return {str(ticker): first for ticker, first in rows}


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
