"""The bar series index (lake migration 027): one ``bar_series`` row per
stored (ticker, interval) of the Parquet bar store, with its first and last
bar and its row count, and the same per partition in ``bar_partitions``.

Why: the Parquet store holds one file per (interval, ticker, year), millions
on a full lake. A query over the ``bars`` view makes DuckDB list every one of
them before it can filter, which takes minutes. Summaries over the whole
store (the market coverage page, the last day with prices) read this small
table instead.

How it stays current:

- :class:`~stonks.store.bars.ParquetBarStore` tells its listener, an
  :class:`Indexer`, which partitions each write replaced, under the
  series' writer lock. The indexer reads those files only (one per
  partition, never the whole glob) and keeps the result with the time it
  read it.
- When the write call ends, the indexer writes every partition row and
  refreshes the touched ``bar_series`` rows from ``bar_partitions`` in one
  transaction, on its own cursor. Parquet files are written at once,
  outside any lake transaction, so the index follows the files even when
  the caller's transaction rolls back. A row only replaces one read
  earlier, so two connections writing the same series cannot leave an
  older reading in place.
- The ``lake_settings`` row ``bar_series_index = 'ready'`` says the tables
  are complete. It is set when a lake starts on Parquet with no bars, when
  the lake moves its bars from the table to Parquet, and by
  :func:`rebuild_from_parquet` (``python -m stonks.store.bars_migrate
  --rebuild-index``) for a store that already held bars before migration
  027. Readers fall back to the ``bars`` view while it is not ready.

A lake whose bars sit in the DuckDB table never reads the index: grouping
the table is fast already.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import duckdb
import pandas as pd

from stonks.store.duck import registered

if TYPE_CHECKING:
    from stonks.store.bars import ParquetBarStore

READY_KEY = "bar_series_index"
_RETRIES = 5
#: Up to this many partitions per write are indexed by key lookups.
_POINT_LIMIT = 64
_HIVE_TYPES = "{'interval': VARCHAR, 'ticker': VARCHAR, 'year': INTEGER}"
_PARTITION_COLS = ["ticker", "interval", "year", "first_bar", "last_bar", "rows", "updated_at"]
_SERIES_FROM_PARTITIONS = (
    "SELECT ticker, interval, MIN(first_bar), MAX(last_bar), SUM(rows), ? "
    "FROM {prefix}bar_partitions{where} GROUP BY ticker, interval"
)


@dataclass(frozen=True)
class RebuildReport:
    series: int
    rows: int
    files: int
    seconds: float


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _lit(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def table_exists(con: duckdb.DuckDBPyConnection) -> bool:
    row = con.execute(
        "SELECT COUNT(*) FROM duckdb_tables() "
        "WHERE database_name = current_database() AND schema_name = 'main' "
        "AND table_name IN ('bar_series', 'bar_partitions')"
    ).fetchone()
    return bool(row and row[0] == 2)


def is_ready(con: duckdb.DuckDBPyConnection) -> bool:
    """Whether the index is complete (False on a lake without it)."""
    try:
        row = con.execute("SELECT value FROM lake_settings WHERE key = ?", [READY_KEY]).fetchone()
    except duckdb.CatalogException:
        return False
    return bool(row and row[0] == "ready") and table_exists(con)


def stored_series(lake: Any, interval: str, wanted: Iterable[str], *, fold_sql: str) -> list[str]:
    """The tickers with a stored series of ``interval`` (its code), spelled
    as stored: at least every one whose folded name (``fold_sql``, SQL over
    ``ticker``) is in ``wanted``.

    A complete index answers with just those rows. Without it the store
    lists every series it holds, one folder each on a Parquet lake, which
    takes minutes on a cold disk (P49). So the result may hold more names:
    callers match them again."""
    names = sorted(set(wanted))
    if not names:
        return []
    if getattr(lake, "bar_series_ready", lambda: False)():
        rows = lake.con.execute(
            "SELECT ticker FROM bar_series "
            f"WHERE interval = ? AND {fold_sql} = ANY(?) ORDER BY ticker",
            [interval, names],
        ).fetchall()
        return [str(r[0]) for r in rows]
    store = getattr(lake, "bar_store", None)
    return list(store.series_tickers(interval)) if store is not None else []


def set_ready(con: duckdb.DuckDBPyConnection, ready: bool, *, schema: str = "") -> None:
    prefix = f"{schema}." if schema else ""
    if ready:
        con.execute(
            f"INSERT OR REPLACE INTO {prefix}lake_settings VALUES (?, 'ready')", [READY_KEY]
        )
    else:
        con.execute(f"DELETE FROM {prefix}lake_settings WHERE key = ?", [READY_KEY])


def clear(con: duckdb.DuckDBPyConnection, *, schema: str = "") -> None:
    """Empty the index and mark it not ready. The caller owns the
    transaction."""
    prefix = f"{schema}." if schema else ""
    con.execute(f"DELETE FROM {prefix}bar_partitions")
    con.execute(f"DELETE FROM {prefix}bar_series")
    set_ready(con, False, schema=schema)


def fill_from_relation(con: duckdb.DuckDBPyConnection, relation: str, *, schema: str = "") -> None:
    """Replace the whole index with the bars of ``relation`` (a table or
    SELECT with the bar columns) and mark it ready. The caller owns the
    transaction."""
    prefix = f"{schema}." if schema else ""
    clear(con, schema=schema)
    now = _now()
    con.execute(
        f"INSERT INTO {prefix}bar_partitions "
        "SELECT ticker, interval, year(timestamp), MIN(timestamp), MAX(timestamp), COUNT(*), ? "
        f"FROM ({relation}) GROUP BY ticker, interval, year(timestamp)",
        [now],
    )
    con.execute(
        f"INSERT INTO {prefix}bar_series "
        + _SERIES_FROM_PARTITIONS.format(prefix=prefix, where=""),
        [now],
    )
    set_ready(con, True, schema=schema)


class Indexer:
    """The lake's :class:`~stonks.store.bars.BarWriteListener`: keeps
    ``bar_partitions`` and ``bar_series`` current on every write of
    ``store``. Does nothing on a lake older than migration 027."""

    def __init__(self, con: duckdb.DuckDBPyConnection, store: ParquetBarStore) -> None:
        self._con = con
        self._store = store
        self._pending: list[tuple[str, str, int, object, object, int, datetime]] = []
        self._enabled: bool | None = None

    def _active(self) -> bool:
        if self._enabled is None:
            self._enabled = table_exists(self._con)
        return self._enabled

    def partitions_written(self, interval: str, ticker: str, years: list[int]) -> None:
        if not self._active():
            return
        cur = self._con.cursor()
        try:
            for year in years:
                files = sorted(self._store.partition_dir(interval, ticker, year).glob("*.parquet"))
                lo = hi = None
                n = 0
                if files:
                    paths = "[" + ", ".join(_lit(p.as_posix()) for p in files) + "]"
                    row = cur.execute(
                        "SELECT MIN(CAST(timestamp AS TIMESTAMP)), "
                        "MAX(CAST(timestamp AS TIMESTAMP)), COUNT(*) "
                        f"FROM read_parquet({paths}, union_by_name = true)"
                    ).fetchone()
                    if row is not None:
                        lo, hi, n = row[0], row[1], int(row[2])
                self._pending.append((ticker, interval, int(year), lo, hi, n, _now()))
        finally:
            cur.close()

    def held(self, interval: str, ticker: str, year: int) -> tuple[datetime, datetime, int] | None:
        """First bar, last bar and row count on record for one partition."""
        if not self._active():
            return None
        cur = self._con.cursor()
        try:
            row = cur.execute(
                "SELECT first_bar, last_bar, rows FROM bar_partitions "
                "WHERE interval = ? AND ticker = ? AND year = ?",
                [interval, ticker, int(year)],
            ).fetchone()
        finally:
            cur.close()
        return None if row is None or row[0] is None else (row[0], row[1], int(row[2]))

    def write_done(self) -> None:
        if not self._pending:
            return
        pending, self._pending = self._pending, []
        frame = pd.DataFrame(pending, columns=_PARTITION_COLS)
        frame = frame.drop_duplicates(["ticker", "interval", "year"], keep="last")
        cur = self._con.cursor()
        try:
            for attempt in range(_RETRIES):
                try:
                    _apply(cur, frame)
                    return
                except (duckdb.TransactionException, duckdb.ConstraintException):
                    # another connection wrote the same rows (a write
                    # conflict, or both inserted a missing row and the later
                    # commit clashed on the key): read them again
                    if attempt == _RETRIES - 1:
                        raise
                    time.sleep(0.01 * (attempt + 1))
        finally:
            cur.close()


def _apply(cur: duckdb.DuckDBPyConnection, frame: pd.DataFrame) -> None:
    cur.execute("BEGIN")
    try:
        if len(frame) <= _POINT_LIMIT:
            _apply_points(cur, frame)
        else:
            _apply_set(cur, frame)
        cur.execute("COMMIT")
    except BaseException:
        cur.execute("ROLLBACK")
        raise


def _count(cur: duckdb.DuckDBPyConnection, sql: str, params: list[object]) -> int:
    row = cur.execute(sql, params).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _apply_points(cur: duckdb.DuckDBPyConnection, frame: pd.DataFrame) -> None:
    """A few partitions (one series written): key lookups, which stay
    fast however large the index grows."""
    key = "ticker = ? AND interval = ? AND year = ?"
    for ticker, interval, year, first_bar, last_bar, rows, updated_at in frame[
        _PARTITION_COLS
    ].itertuples(index=False, name=None):
        k = [ticker, interval, int(year)]
        stamp = pd.Timestamp(updated_at).to_pydatetime()
        if rows == 0:
            cur.execute(f"DELETE FROM bar_partitions WHERE {key} AND updated_at <= ?", [*k, stamp])
            continue
        values = [
            pd.Timestamp(first_bar).to_pydatetime(),
            pd.Timestamp(last_bar).to_pydatetime(),
            int(rows),
            stamp,
        ]
        changed = _count(
            cur,
            "UPDATE bar_partitions SET first_bar = ?, last_bar = ?, rows = ?, updated_at = ? "
            f"WHERE {key} AND updated_at <= ?",
            [*values, *k, stamp],
        )
        if not changed and not _count(cur, f"SELECT COUNT(*) FROM bar_partitions WHERE {key}", k):
            cur.execute("INSERT INTO bar_partitions VALUES (?, ?, ?, ?, ?, ?, ?)", [*k, *values])
    now = _now()
    for ticker, interval in frame[["ticker", "interval"]].drop_duplicates().itertuples(index=False):
        row = cur.execute(
            "SELECT MIN(first_bar), MAX(last_bar), SUM(rows) FROM bar_partitions "
            "WHERE ticker = ? AND interval = ?",
            [ticker, interval],
        ).fetchone()
        series = [ticker, interval]
        if row is None or row[2] is None:
            cur.execute("DELETE FROM bar_series WHERE ticker = ? AND interval = ?", series)
            continue
        values = [row[0], row[1], int(row[2]), now]
        changed = _count(
            cur,
            "UPDATE bar_series SET first_bar = ?, last_bar = ?, rows = ?, updated_at = ? "
            "WHERE ticker = ? AND interval = ?",
            [*values, *series],
        )
        if not changed:
            cur.execute("INSERT INTO bar_series VALUES (?, ?, ?, ?, ?, ?)", [*series, *values])


def _apply_set(cur: duckdb.DuckDBPyConnection, frame: pd.DataFrame) -> None:
    """Many partitions (a bulk day, a copy): set statements."""
    name = "_bar_partitions_in"
    touched = f"(SELECT DISTINCT ticker, interval FROM {name})"
    with registered(cur, name, frame):
        cur.execute(
            "INSERT INTO bar_partitions "
            f"SELECT ticker, interval, year, first_bar, last_bar, rows, updated_at FROM {name} "
            "WHERE rows > 0 "
            "ON CONFLICT (ticker, interval, year) DO UPDATE SET "
            "first_bar = EXCLUDED.first_bar, last_bar = EXCLUDED.last_bar, "
            "rows = EXCLUDED.rows, updated_at = EXCLUDED.updated_at "
            "WHERE EXCLUDED.updated_at >= bar_partitions.updated_at"
        )
        cur.execute(
            f"DELETE FROM bar_partitions USING {name} f "
            "WHERE f.rows = 0 AND bar_partitions.ticker = f.ticker "
            "AND bar_partitions.interval = f.interval AND bar_partitions.year = f.year "
            "AND bar_partitions.updated_at <= f.updated_at"
        )
        cur.execute(
            "INSERT OR REPLACE INTO bar_series "
            + _SERIES_FROM_PARTITIONS.format(
                prefix="", where=f" WHERE (ticker, interval) IN {touched}"
            ),
            [_now()],
        )
        cur.execute(
            f"DELETE FROM bar_series WHERE (ticker, interval) IN {touched} "
            "AND (ticker, interval) NOT IN (SELECT ticker, interval FROM bar_partitions "
            f"WHERE (ticker, interval) IN {touched})"
        )


def has_series(store: ParquetBarStore) -> bool:
    """Whether the store holds any series directory (the sentinel and the
    lock directory aside). Cheap: stops at the first one."""
    return next(_series_dirs(store.root), None) is not None


def _series_dirs(root: Path) -> Iterator[Path]:
    """Every ``interval=*/ticker=*`` directory, the sentinel excluded."""
    if not root.is_dir():
        return
    with os.scandir(root) as intervals:
        interval_dirs = sorted(
            e.path
            for e in intervals
            if e.is_dir() and e.name.startswith("interval=") and e.name != "interval=_"
        )
    for interval_dir in interval_dirs:
        with os.scandir(interval_dir) as tickers:
            names = sorted(e.name for e in tickers if e.is_dir() and e.name.startswith("ticker="))
        for name in names:
            yield Path(interval_dir) / name


def _series_files(series: Path) -> list[str]:
    out: list[str] = []
    with os.scandir(series) as years:
        year_dirs = [e.path for e in years if e.is_dir() and e.name.startswith("year=")]
    for year_dir in year_dirs:
        with os.scandir(year_dir) as entries:
            out.extend(
                Path(e.path).as_posix()
                for e in entries
                if e.is_file() and e.name.endswith(".parquet")
            )
    return out


def rebuild_from_parquet(
    con: duckdb.DuckDBPyConnection,
    store: ParquetBarStore,
    *,
    batch_size: int = 2000,
    progress: Callable[[int, int], None] | None = None,
) -> RebuildReport:
    """Fill the index from every file of ``store``, ``batch_size`` series
    per query, then mark it ready. The index is emptied and marked not
    ready first, so an interrupted rebuild leaves readers on the slow but
    correct path; run it again to finish. Needs no concurrent writer on
    the store: run it while ``stonks serve`` is stopped.
    ``progress(series, files)`` is called after each batch."""
    started = time.perf_counter()
    con.execute("BEGIN")
    try:
        clear(con)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    series_done = files_done = 0
    batch: list[str] = []
    batch_series = 0

    def flush() -> None:
        nonlocal series_done, files_done, batch, batch_series
        if batch:
            con.execute(
                "INSERT OR REPLACE INTO bar_partitions "
                "SELECT ticker, interval, year, MIN(CAST(timestamp AS TIMESTAMP)), "
                "MAX(CAST(timestamp AS TIMESTAMP)), COUNT(*), ? "
                f"FROM read_parquet(?, hive_partitioning = true, hive_types = {_HIVE_TYPES}, "
                "union_by_name = true) GROUP BY ticker, interval, year",
                [_now(), batch],
            )
        series_done += batch_series
        files_done += len(batch)
        batch, batch_series = [], 0
        if progress is not None:
            progress(series_done, files_done)

    for series in _series_dirs(store.root):
        files = _series_files(series)
        if files:
            batch.extend(files)
            batch_series += 1
        if batch_series >= batch_size:
            flush()
    flush()
    con.execute("BEGIN")
    try:
        con.execute(
            "INSERT INTO bar_series " + _SERIES_FROM_PARTITIONS.format(prefix="", where=""),
            [_now()],
        )
        set_ready(con, True)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    row = con.execute("SELECT COUNT(*), COALESCE(SUM(rows), 0) FROM bar_series").fetchone()
    assert row is not None
    return RebuildReport(
        series=int(row[0]),
        rows=int(row[1]),
        files=files_done,
        seconds=round(time.perf_counter() - started, 3),
    )
