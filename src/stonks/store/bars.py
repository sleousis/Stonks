"""Where the lake keeps its OHLCV bars: the :class:`BarStore` seam.

Two stores implement it:

- :class:`DuckDBTableBarStore` — the ``bars`` table inside the lake's
  DuckDB file (migration 003). The default, and what every test lake uses.
- :class:`ParquetBarStore` — hive-partitioned Parquet files next to the
  lake file::

      <lake dir>/bars/interval=<code>/ticker=<id>/year=<yyyy>/part-0.parquet

  DuckDB lets one process at a time open a database file for writing, so
  while ``stonks serve`` holds the lake no other process can read the
  table. Parquet files can be read by any number of processes while one
  writer updates them.

Parquet layout and write protocol:

- A partition is one ``(interval, ticker, year)`` directory holding one
  file, ``part-0.parquet``. The files carry ``timestamp`` and the value
  columns; ``interval``, ``ticker`` and ``year`` come from the path.
  Path values are percent-encoded (DuckDB decodes them on read), so
  tickers such as ``ES=F`` or ``^GSPC`` are safe. Two tickers that differ
  only by case are refused: they would share a directory on Windows and
  macOS.
- An upsert rewrites each affected partition: read the existing file,
  merge the new rows (last write wins per ``timestamp``), write a temp
  file (``*.tmp``, which no reader glob matches) in the same directory and
  ``os.replace`` it over ``part-0.parquet``. Readers therefore see either
  the old or the new file, never a partial one, and never both. Any other
  ``*.parquet`` file in the partition is folded in and removed
  (compaction), and leftover temp files of a crashed writer are deleted.
- The temp file is flushed to the disk before it takes the old one's place,
  so a power cut leaves the old year or the new one, never an empty file.
- A file whose content cannot be decoded (checked on a connection of its
  own, so a process in trouble never blames a good file) is *damaged*
  (:class:`BarPartitionDamaged`). It stays where it is and every read of
  its series fails, until one write brings the whole year again. That write
  keeps the damaged file under ``bars/_damaged/`` and puts the new one in
  its place. A write of a few days is refused: it would turn a lost year
  into a short one that looks complete.
- Writers take an inter-process lock per ``(interval, ticker)`` series
  (``bars/_locks/...``) for the whole read-merge-replace, so two writers
  never interleave on a partition. Readers take no lock.
- On Windows ``os.replace`` fails while a reader has the target open; the
  writer retries until ``lock_timeout``. Readers never wait.
- A multi-year upsert is atomic per partition, not across partitions. One
  that fails half way has replaced some years: each year is reported to the
  listener, the revision log and the write log as soon as it is replaced, so
  what is on record follows the files.
- Timestamps are stored as naive UTC ``TIMESTAMP``, like the table: the
  connection runs with ``TimeZone = 'UTC'`` and tz-aware input is
  converted to UTC before the time zone is dropped.
- An empty, zero-row sentinel partition (``interval=_/ticker=_/year=0``)
  keeps the reader glob non-empty, so the ``bars`` view works on an empty
  store.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Protocol
from urllib.parse import quote, unquote

import duckdb
import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.frames import rows as masked
from stonks.logging import get_logger
from stonks.store.bar_revisions import RevisionSink, changed_rows_sql
from stonks.store.bar_series import stored_series
from stonks.store.bar_writes import WriteSink, WriteTag
from stonks.store.duck import connect_memory, registered
from stonks.store.filelock import FileLock
from stonks.store.queries import fetch_scalar

if TYPE_CHECKING:
    from stonks.store.lake import DuckDBLake

BarBackend = Literal["duckdb", "parquet"]

BAR_COLUMNS: tuple[str, ...] = (
    "ticker",
    "timestamp",
    "interval",
    "open",
    "high",
    "low",
    "close",
    "adj_close",
    "volume",
)
BAR_KEY: tuple[str, ...] = ("ticker", "timestamp", "interval")

# Columns inside a partition file, with the table's declared types.
_log = get_logger("stonks.store.bars")


def _file_facts(path: Path) -> dict[str, Any]:
    """Size and modified time of a stored file, for the unreadable log line."""
    try:
        st = path.stat()
    except OSError as exc:
        return {"path": str(path), "stat_error": str(exc)}
    return {
        "path": str(path),
        "bytes": st.st_size,
        "modified": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(timespec="seconds"),
    }


_FILE_TYPES: tuple[tuple[str, str], ...] = (
    ("timestamp", "TIMESTAMP"),
    ("open", "DOUBLE"),
    ("high", "DOUBLE"),
    ("low", "DOUBLE"),
    ("close", "DOUBLE"),
    ("adj_close", "DOUBLE"),
    ("volume", "BIGINT"),
)
_FILE_COLS = ", ".join(name for name, _ in _FILE_TYPES)
_TYPED_FILE_COLS = ", ".join(f"CAST({n} AS {t}) AS {n}" for n, t in _FILE_TYPES)
_GET_COLS = ("ticker", "timestamp", "open", "high", "low", "close", "adj_close", "volume")
_HIVE_TYPES = "{'interval': VARCHAR, 'ticker': VARCHAR, 'year': INTEGER}"
_EMPTY_BARS_SQL = (
    "SELECT CAST(NULL AS VARCHAR) AS ticker, CAST(NULL AS TIMESTAMP) AS timestamp, "
    "CAST(NULL AS VARCHAR) AS interval, CAST(NULL AS DOUBLE) AS open, "
    "CAST(NULL AS DOUBLE) AS high, CAST(NULL AS DOUBLE) AS low, "
    "CAST(NULL AS DOUBLE) AS close, CAST(NULL AS DOUBLE) AS adj_close, "
    "CAST(NULL AS BIGINT) AS volume WHERE false"
)
_CHECKSUM_SQL = (
    "SELECT ticker, interval, COUNT(*) AS n, "
    "SUM(hash(timestamp, open, high, low, close, adj_close, volume)) AS checksum "
    "FROM ({relation}) GROUP BY ticker, interval"
)

PART_FILE = "part-0.parquet"
_SENTINEL = ("_", "_", 0)
_LOCK_DIR = "_locks"
#: Where a damaged file is kept once a write brought its year again.
DAMAGED_DIR = "_damaged"
#: The share of a damaged year's bars a write must bring to replace it (a
#: vendor may have dropped or refused a bar since).
_WHOLE_YEAR_SHARE = 0.9

#: ``(interval, ticker, year)`` of one partition.
type _Partition = tuple[str, str, int]


class BarPartitionUnreadable(Exception):
    """A stored Parquet partition could not be read, twice in a row.

    One ticker's problem: the ingest pipeline counts the ticker as failed
    and moves on (it is a soft fail). The file is never deleted."""


class BarPartitionDamaged(BarPartitionUnreadable):
    """The content of a stored partition is damaged: it fails on a
    connection of its own too. ``files`` are the damaged ones. Only a write
    that brings their whole years again replaces them."""

    def __init__(self, message: str, files: list[Path]) -> None:
        super().__init__(message)
        self.files = files


class TickerCaseClashError(ValueError):
    """A ticker differs only by case from a stored series. One ticker's
    problem: the ingest pipeline counts it as failed and moves on."""


#: DuckDB errors reading a Parquet file (bad magic bytes, a ZSTD or Thrift
#: decode failure, a short read).
_PARQUET_READ_ERRORS = (duckdb.InvalidInputException, duckdb.IOException)


class BarWriteListener(Protocol):
    """Hears about every write of a :class:`ParquetBarStore`."""

    def partitions_written(self, interval: str, ticker: str, years: list[int]) -> None:
        """The ``years`` partitions of one series were replaced; called
        under the series' writer lock."""

    def write_done(self) -> None:
        """An upsert or delete call ended (also on failure)."""

    def held(self, interval: str, ticker: str, year: int) -> tuple[datetime, datetime, int] | None:
        """First bar, last bar and row count on record for one partition,
        ``None`` when nothing is."""


class BarStore(ABC):
    """Storage for the lake's ``bars`` (key ``(ticker, timestamp,
    interval)``). ``DuckDBLake`` routes every bar read and write through
    one of these; SQL elsewhere keeps reading the ``bars`` relation."""

    backend: ClassVar[BarBackend]
    #: Hears about stored bars an upsert changed (``store/bar_revisions.py``).
    #: The lake sets it for the length of one ``upsert_bars`` call.
    revision_sink: RevisionSink | None = None
    #: Hears about every upserted frame and who wrote it, after the write
    #: (``store/bar_writes.py``). The lake sets it once.
    write_sink: WriteSink | None = None
    #: Who writes the bars in progress (``bar_writes.write_tag``).
    write_tag: WriteTag = WriteTag()

    @abstractmethod
    def upsert(self, frame: pd.DataFrame) -> int:
        """Last-write-wins upsert of ``frame`` (columns :data:`BAR_COLUMNS`);
        returns ``len(frame)``."""

    def _written(self, frame: pd.DataFrame) -> None:
        """Report an upserted ``frame`` to :attr:`write_sink`."""
        if self.write_sink is not None and not frame.empty:
            self.write_sink(frame, self.write_tag)

    @abstractmethod
    def get(self, ticker: str, interval: Interval, start: Any, end: Any) -> pd.DataFrame:
        """Bars of one series inside ``[start, end]``, oldest first, columns
        ``ticker, timestamp, open, high, low, close, adj_close, volume``."""

    @abstractmethod
    def delete(self, ticker: str, interval: Interval, timestamps: Iterable[Any]) -> int:
        """Remove the bars of one series at ``timestamps`` (naive UTC);
        returns how many were removed."""

    @abstractmethod
    def aggregate(
        self, ticker: str, source: Interval, target: Interval, *, skip: Sequence[datetime] = ()
    ) -> int:
        """Rebuild ``target`` bars of ``ticker`` from its ``source`` bars,
        except the ``skip`` ones (target bar starts);
        returns the net number of new ``target`` rows."""

    @abstractmethod
    def series_checksums(self) -> dict[tuple[str, str], tuple[int, int]]:
        """``{(ticker, interval): (rows, checksum)}`` over every stored bar;
        equal for two stores holding the same bars."""

    def series_tickers(self, interval: str | Interval) -> list[str]:
        """Every ticker with a stored series of ``interval``, spelled as
        stored (:func:`canonical_tickers` reads it). This default knows
        none."""
        return []

    def relation(self, tickers: Iterable[str], interval: str | Interval | None = None) -> str:
        """A parenthesised SELECT over the bars of ``tickers`` (and of
        ``interval`` when given, every interval otherwise), with the
        ``bars`` columns and types, to use after ``FROM`` (it may take an
        alias). Empty for no tickers. Use it for every read of a known set
        of tickers: on the Parquet store it names only their files, where
        the full ``bars`` view makes DuckDB list every partition first.

        This default filters the ``bars`` relation (the lake's table)."""
        wanted = _unique(tickers)
        if not wanted:
            return f"({_EMPTY_BARS_SQL})"
        where = f"ticker IN ({', '.join(_lit(t) for t in wanted)})"
        if interval is not None:
            where += f" AND interval = {_lit(_code(interval))}"
        return f"(SELECT {', '.join(BAR_COLUMNS)} FROM bars WHERE {where})"


def open_bar_reader(root: str | Path) -> duckdb.DuckDBPyConnection:
    """A new in-memory DuckDB connection with ``bars`` and ``prices`` views
    over the Parquet bar store at ``root`` (``<lake dir>/bars``), for a
    process that cannot open the lake file because another one holds its
    write lock. The views re-read the files on every query."""
    con = connect_memory()
    try:
        store = ParquetBarStore(root, con, read_only=True)
        store.install_view("bars")
        con.execute(
            "CREATE VIEW prices AS SELECT ticker, CAST(timestamp AS DATE) AS date, "
            "open, high, low, close, adj_close, volume FROM bars WHERE interval = '1d'"
        )
    except BaseException:
        con.close()
        raise
    return con


def checksums(
    con: duckdb.DuckDBPyConnection, relation: str
) -> dict[tuple[str, str], tuple[int, int]]:
    rows = con.execute(_CHECKSUM_SQL.format(relation=relation)).fetchall()
    return {(t, i): (int(n), int(c)) for t, i, n, c in rows}


def _aggregate_sql(
    source_relation: str, ticker: str, target: Interval, skip: Sequence[datetime] = ()
) -> str:
    """OHLCV time-bucket aggregation of one ticker's source bars:
    open = first, close = last, high = max, low = min, volume = sum,
    ``adj_close`` = last ``adj_close`` (the vendor's adjusted close of the
    bucket's last bar, so weekly and monthly bars keep the adjustment)."""
    stamps = ", ".join(f"TIMESTAMP {_lit(at.isoformat(sep=' '))}" for at in skip)
    keep = f" WHERE bucket NOT IN ({stamps})" if stamps else ""
    return f"""
        SELECT {_lit(ticker)} AS ticker, bucket AS timestamp, {_lit(target.code)} AS interval,
               open, high, low, close, adj_close, volume
          FROM (
            SELECT time_bucket({target.duckdb_interval}, timestamp) AS bucket,
                   arg_min(open, timestamp) AS open,
                   max(high) AS high,
                   min(low) AS low,
                   arg_max(close, timestamp) AS close,
                   arg_max(adj_close, timestamp) AS adj_close,
                   sum(volume) AS volume
              FROM {source_relation}
             GROUP BY bucket
          ){keep}
    """


class DuckDBTableBarStore(BarStore):
    """Bars in the lake's own ``bars`` table."""

    backend: ClassVar[BarBackend] = "duckdb"

    def __init__(self, lake: DuckDBLake) -> None:
        self._lake = lake

    def upsert(self, frame: pd.DataFrame) -> int:
        sink = self.revision_sink
        changed = self._changed(frame) if sink is not None and not frame.empty else None
        count = self._lake._upsert(
            frame, table="bars", cols=BAR_COLUMNS, pk=BAR_KEY, nulls_overwrite=True
        )
        if sink is not None and changed is not None and not changed.empty:
            sink(changed)
        self._written(frame)
        return count

    def _changed(self, frame: pd.DataFrame) -> pd.DataFrame:
        """The stored bars ``frame`` changes (see ``store/bar_revisions.py``)."""
        batch = frame[list(BAR_COLUMNS)].reset_index(drop=True).copy(deep=True)
        batch["_ord"] = np.arange(len(batch), dtype=np.int64)
        view = f"_bars_rev_{uuid.uuid4().hex}"
        cols = ", ".join(BAR_COLUMNS)
        new = (
            f"(SELECT {cols} FROM {view} QUALIFY row_number() OVER "
            "(PARTITION BY ticker, interval, timestamp ORDER BY _ord DESC) = 1)"
        )
        con = self._lake.con
        with registered(con, view, batch):
            return con.execute(changed_rows_sql("bars", new, keys=BAR_KEY)).fetchdf()

    def get(self, ticker: str, interval: Interval, start: Any, end: Any) -> pd.DataFrame:
        return self._lake.con.execute(
            """
            SELECT ticker, timestamp, open, high, low, close, adj_close, volume
              FROM bars
             WHERE ticker = ? AND interval = ? AND timestamp BETWEEN ? AND ?
             ORDER BY timestamp
            """,
            [ticker, interval.code, start, end],
        ).fetchdf()

    def delete(self, ticker: str, interval: Interval, timestamps: Iterable[Any]) -> int:
        stamps = [pd.Timestamp(t).to_pydatetime() for t in timestamps]
        if not stamps:
            return 0
        sql = "FROM bars WHERE ticker = ? AND interval = ? AND timestamp = ANY(?)"
        params = [ticker, interval.code, stamps]
        con = self._lake.con
        with self._lake.transaction():
            n = int(fetch_scalar(con, f"SELECT COUNT(*) {sql}", params))
            con.execute(f"DELETE {sql}", params)
        return n

    def aggregate(
        self, ticker: str, source: Interval, target: Interval, *, skip: Sequence[datetime] = ()
    ) -> int:
        con = self._lake.con
        src = (
            f"(SELECT * FROM bars WHERE ticker = {_lit(ticker)} AND interval = {_lit(source.code)})"
        )
        sql = f"""
            INSERT INTO bars ({", ".join(BAR_COLUMNS)})
            {_aggregate_sql(src, ticker, target, skip)}
            ON CONFLICT (ticker, timestamp, interval) DO UPDATE SET
                open = EXCLUDED.open,
                high = EXCLUDED.high,
                low = EXCLUDED.low,
                close = EXCLUDED.close,
                adj_close = EXCLUDED.adj_close,
                volume = EXCLUDED.volume
        """
        # Net new rows over just this ticker's target slice (the INSERT's
        # own row count would include ON CONFLICT updates).
        count_sql = "SELECT COUNT(*) FROM bars WHERE ticker = ? AND interval = ?"
        with self._lake.transaction():
            before = int(fetch_scalar(con, count_sql, [ticker, target.code]))
            con.execute(sql)
            after = int(fetch_scalar(con, count_sql, [ticker, target.code]))
        return after - before

    def series_checksums(self) -> dict[tuple[str, str], tuple[int, int]]:
        return checksums(self._lake.con, "SELECT * FROM bars")

    def series_tickers(self, interval: str | Interval) -> list[str]:
        rows = self._lake.con.execute(
            "SELECT DISTINCT ticker FROM bars WHERE interval = ?", [_code(interval)]
        ).fetchall()
        return sorted(str(r[0]) for r in rows)


class ParquetBarStore(BarStore):
    """Bars in hive-partitioned Parquet files under ``root`` (see the
    module doc). ``con`` is the DuckDB connection used to read and write
    the files (the lake's own, or any connection); it is switched to
    ``TimeZone = 'UTC'``."""

    backend: ClassVar[BarBackend] = "parquet"

    def __init__(
        self,
        root: str | Path,
        con: duckdb.DuckDBPyConnection,
        *,
        read_only: bool = False,
        lock_timeout: float = 60.0,
    ) -> None:
        self.root = Path(root)
        self.read_only = read_only
        self.lock_timeout = lock_timeout
        self._con = con
        #: Told which partitions each write or delete replaced (under the
        #: series' writer lock) and when the call ends. The lake keeps its
        #: ``bar_series`` index current with it (see ``store/bar_series.py``).
        self.listener: BarWriteListener | None = None
        #: Per interval directory, ``{casefolded name: stored name}`` of its
        #: series, listed at most once per store and kept current by the
        #: writes (``_check_case``). Only case-sensitive file systems need it.
        self._series_names: dict[Path, dict[str, str]] = {}
        self._case_insensitive: bool | None = None
        #: What :meth:`_damaged` found per file, with the size and time the
        #: file had, so a second look at the same files costs one stat each.
        self._verdicts: dict[Path, tuple[int, int, bool]] = {}
        con.execute("SET TimeZone = 'UTC'")

    # ---- layout ------------------------------------------------------------

    @property
    def glob(self) -> str:
        return f"{self.root.as_posix()}/interval=*/ticker=*/year=*/*.parquet"

    def ensure_layout(self) -> None:
        """Create ``root`` and the empty sentinel partition (idempotent)."""
        self._check_writable()
        self._write_sentinel()

    def _write_sentinel(self) -> None:
        sentinel = self.partition_dir(*_SENTINEL) / PART_FILE
        if sentinel.exists():
            return
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        empty = f"SELECT {_TYPED_FILE_COLS} FROM ({_EMPTY_BARS_SQL})"
        self._write_file(empty, sentinel)

    def series_dir(self, interval: str, ticker: str) -> Path:
        return self.root / f"interval={_encode(interval)}" / f"ticker={_encode(ticker)}"

    def partition_dir(self, interval: str, ticker: str, year: int) -> Path:
        return self.series_dir(interval, ticker) / f"year={int(year)}"

    def files(
        self, *, tickers: Iterable[str] | None = None, intervals: Iterable[str] | None = None
    ) -> list[Path]:
        """Every partition file (sentinel excluded), optionally narrowed to
        some tickers / interval codes, sorted by path.

        With ``tickers`` only those tickers' series directories are listed
        (never the whole store, which holds millions of files); a ticker is
        matched by its exact spelling, as :meth:`series_globs` does."""
        wanted_i = None if intervals is None else set(intervals)
        if tickers is not None:
            codes = self._interval_codes()
            if wanted_i is not None:
                codes = [c for c in codes if c in wanted_i]
            out = [
                path
                for code in codes
                for ticker in _unique(tickers)
                for path in _series_files(self.series_dir(code, ticker))
            ]
            return sorted(out)
        out = []
        for path in self.root.glob("interval=*/ticker=*/year=*/*.parquet"):
            interval, ticker, year = _partition_of(path)
            if (interval, ticker, year) == _SENTINEL:
                continue
            if wanted_i is not None and interval not in wanted_i:
                continue
            out.append(path)
        return sorted(out)

    def install_view(self, name: str, *, temp: bool = False) -> None:
        """Create (or replace) view ``name`` over every stored bar on this
        store's connection, without listing the partition files.

        DuckDB binds a view when it is created, and binding
        ``read_parquet(<glob>)`` lists every file the glob matches. On a
        store with millions of partitions that took minutes on every lake
        open. So the view reads its file pattern from a session variable:
        it is bound while the variable names one file (the sentinel, else
        the first file found), then the variable is set to the full glob,
        which DuckDB expands only when a query runs. Same columns and the
        same results as a view over :meth:`view_sql`."""
        kind = "TEMP VIEW" if temp else "VIEW"
        bind_file = self._bind_file()
        if bind_file is None:  # nothing stored and a read-only file system
            self._con.execute(f"CREATE OR REPLACE {kind} {name} AS {_EMPTY_BARS_SQL}")
            return
        variable = f"stonks_{name}_glob"
        self._con.execute(f"SET VARIABLE {variable} = ?", [bind_file.as_posix()])
        self._con.execute(
            f"CREATE OR REPLACE {kind} {name} AS "
            f"{self._select_from(f'getvariable({_lit(variable)})')}"
        )
        self._con.execute(f"SET VARIABLE {variable} = ?", [self.glob])

    def _bind_file(self) -> Path | None:
        """One partition file to bind a view against: the sentinel (one
        stat), else the first file found, else a newly written sentinel.
        ``None`` when the store is empty and the sentinel cannot be written."""
        sentinel = self.partition_dir(*_SENTINEL) / PART_FILE
        if sentinel.is_file():
            return sentinel
        first = next(iter(self.root.glob("interval=*/ticker=*/year=*/*.parquet")), None)
        if first is not None:
            return first
        try:
            self._write_sentinel()
        except (OSError, duckdb.Error):
            return None
        return sentinel

    def _select_from(self, source: str) -> str:
        return (
            f"SELECT ticker, timestamp, interval, open, high, low, close, adj_close, volume "
            f"FROM read_parquet({source}, hive_partitioning = true, "
            f"hive_types = {_HIVE_TYPES})"
        )

    def view_sql(self) -> str:
        """A SELECT over every stored bar with the ``bars`` table's columns;
        the lake exposes it as the ``bars`` view.

        A view over a glob that matches nothing cannot be created, and a
        view fixed to "empty" would never see later writes. So when the
        store has no file yet, the empty sentinel partition is written
        first, even by a read-only store (it holds no bars). Only when that
        fails (a read-only file system) is the view fixed to empty."""
        if not any(self.root.glob("interval=*/ticker=*/year=*/*.parquet")):
            try:
                self._write_sentinel()
            except (OSError, duckdb.Error):
                return _EMPTY_BARS_SQL
        return self._select_from(_lit(self.glob))

    def relation(self, tickers: Iterable[str], interval: str | Interval | None = None) -> str:
        globs = self.series_globs(tickers, interval)
        if not globs:
            return f"({_EMPTY_BARS_SQL})"
        return f"({self._select_from(_list(globs))})"

    def files_relation(self, paths: Iterable[Path]) -> str:
        """A parenthesised SELECT with the ``bars`` columns over exactly
        ``paths`` (partition files the caller knows exist, such as the ones
        the ``bar_partitions`` index names), with no folder listing."""
        paths = list(paths)
        if not paths:
            return f"({_EMPTY_BARS_SQL})"
        return f"({self._select_from(_list(paths))})"

    def series_globs(
        self, tickers: Iterable[str], interval: str | Interval | None = None
    ) -> list[Path]:
        """``<series dir>/year=*/*.parquet`` for every stored series of
        ``tickers`` (of ``interval``, or of every interval) that holds at
        least one file, so the pattern always matches. A ticker is matched
        by its exact spelling, also on case-insensitive file systems."""
        wanted = _unique(tickers)
        if not wanted:
            return []
        intervals = self._interval_codes() if interval is None else [_code(interval)]
        out = []
        for code in intervals:
            for ticker in wanted:
                series = self.series_dir(code, ticker)
                if _has_files(series):
                    out.append(series / "year=*" / "*.parquet")
        return out

    def series_tickers(self, interval: str | Interval) -> list[str]:
        """Every ticker with a series directory of ``interval`` (one
        directory listing, no file is read)."""
        code = _code(interval)
        try:
            with os.scandir(self.root / f"interval={_encode(code)}") as entries:
                names = [e.name for e in entries if e.name.startswith("ticker=") and e.is_dir()]
        except (FileNotFoundError, NotADirectoryError):
            return []
        out = [unquote(n.split("=", 1)[1]) for n in names]
        return sorted(t for t in out if (code, t) != _SENTINEL[:2])

    def _interval_codes(self) -> list[str]:
        try:
            entries = list(os.scandir(self.root))
        except FileNotFoundError:
            return []
        codes = []
        for entry in entries:
            name = entry.name
            if not name.startswith("interval=") or not entry.is_dir():
                continue
            code = unquote(name.split("=", 1)[1])
            if code != _SENTINEL[0]:
                codes.append(code)
        return sorted(codes)

    # ---- reads ---------------------------------------------------------------

    def get(self, ticker: str, interval: Interval, start: Any, end: Any) -> pd.DataFrame:
        series = self.series_dir(interval.code, ticker)
        if not any(series.glob("year=*/*.parquet")):
            return self._con.execute(
                f"SELECT {', '.join(_GET_COLS)} FROM ({_EMPTY_BARS_SQL})"
            ).fetchdf()
        where = "timestamp BETWEEN ? AND ?"
        lo, hi = _year_of(start), _year_of(end)
        if lo is not None and hi is not None:
            where += f" AND year BETWEEN {lo} AND {hi}"
        return self._read_or_refuse(
            ticker,
            sorted(series.glob("year=*/*.parquet")),
            lambda: self._con.execute(
                f"""
                SELECT CAST(? AS VARCHAR) AS ticker, {_FILE_COLS}
                  FROM read_parquet({_lit(series.as_posix() + "/year=*/*.parquet")},
                                    hive_partitioning = true, hive_types = {_HIVE_TYPES})
                 WHERE {where}
                 ORDER BY timestamp
                """,
                [ticker, start, end],
            ).fetchdf(),
        )

    def _read_or_refuse[T](self, ticker: str, files: list[Path], read: Callable[[], T]) -> T:
        """``read()`` the stored files of one series, once more when DuckDB
        fails to decode one, then :class:`BarPartitionUnreadable`.

        On 2026-12-06 one such failure aborted whole data updates (501 of
        520 failed runs), while every file named decoded fine in a fresh
        process. The log line keeps what the next case needs to find the
        cause."""
        try:
            return read()
        except _PARQUET_READ_ERRORS as first:
            _log.warning(
                "bars.partition_read_retry", ticker=ticker, error=str(first).splitlines()[0]
            )
            try:
                return read()
            except _PARQUET_READ_ERRORS as exc:
                _log.error(
                    "bars.partition_unreadable",
                    ticker=ticker,
                    files=[_file_facts(f) for f in files],
                    error=str(exc),
                )
                message = f"stored bars of {ticker} are unreadable: {str(exc).splitlines()[0]}"
                damaged = self._damaged(files)
                if damaged:
                    raise BarPartitionDamaged(message, damaged) from exc
                raise BarPartitionUnreadable(message) from exc

    def damaged_files(
        self, tickers: Iterable[str], interval: str | Interval | None = None
    ) -> dict[str, list[Path]]:
        """``{ticker: files}`` of the damaged partition files of ``tickers``
        (those with none are absent). Decodes every file it has not judged
        yet, so ask only after a read failed."""
        codes = None if interval is None else [_code(interval)]
        out: dict[str, list[Path]] = {}
        for path in self._damaged(self.files(tickers=tickers, intervals=codes)):
            out.setdefault(_partition_of(path)[1], []).append(path)
        return out

    def _damaged(self, files: Iterable[Path]) -> list[Path]:
        """Those of ``files`` whose content cannot be decoded, judged on a
        connection of its own: on 2026-12-06 good files failed in a process
        in trouble. A file that cannot be opened at all (held by another
        process, gone) is not judged damaged."""
        out = []
        con: duckdb.DuckDBPyConnection | None = None
        try:
            for path in files:
                try:
                    st = path.stat()
                except OSError:
                    continue
                facts = (st.st_size, st.st_mtime_ns)
                seen = self._verdicts.get(path)
                if seen is None or seen[:2] != facts:
                    if con is None:
                        con = connect_memory()
                    broken = is_damaged(con, path)
                    if broken is None:
                        continue
                    seen = self._verdicts[path] = (*facts, broken)
                if seen[2]:
                    out.append(path)
        finally:
            if con is not None:
                con.close()
        return out

    def count(self, ticker: str, interval: str) -> int:
        files = sorted(self.series_dir(interval, ticker).glob("year=*/*.parquet"))
        if not files:
            return 0
        return int(fetch_scalar(self._con, f"SELECT COUNT(*) FROM read_parquet({_list(files)})"))

    def series_checksums(self) -> dict[tuple[str, str], tuple[int, int]]:
        return checksums(self._con, self.view_sql())

    # ---- writes ----------------------------------------------------------------

    def upsert(self, frame: pd.DataFrame) -> int:
        if frame.empty:
            return 0
        self._check_writable()
        # A real copy: DuckDB cannot scan columns with negative strides
        # (e.g. a frame reversed with ``iloc[::-1]``).
        staged = frame[list(BAR_COLUMNS)].reset_index(drop=True).copy(deep=True)
        staged["_ord"] = np.arange(len(staged), dtype=np.int64)
        view = f"_bars_in_{uuid.uuid4().hex}"
        typed = ", ".join(
            [
                "CAST(ticker AS VARCHAR) AS ticker",
                "CAST(interval AS VARCHAR) AS interval",
                _TYPED_FILE_COLS,
                "_ord",
            ]
        )
        landed: list[_Partition] = []
        try:
            with (
                registered(self._con, view, staged),
                self._stage(f"SELECT {typed} FROM {view}") as stage,
            ):
                self._write_stage(stage, landed)
        except BaseException:
            if landed:  # the writer of the years already replaced
                self._written(_rows_in(frame, landed))
            raise
        self._written(frame)
        return len(frame)

    def delete(self, ticker: str, interval: Interval, timestamps: Iterable[Any]) -> int:
        self._check_writable()
        stamps = [pd.Timestamp(t).to_pydatetime() for t in timestamps]
        if not stamps:
            return 0
        removed = 0
        by_year: dict[int, list[datetime]] = {}
        for ts in stamps:
            by_year.setdefault(ts.year, []).append(ts)
        with self._series_lock(interval.code, ticker, required=True), self._notify_done():
            for year, wanted in sorted(by_year.items()):
                part = self.partition_dir(interval.code, ticker, year)
                existing = sorted(part.glob("*.parquet"))
                if not existing:
                    continue
                rows = f"read_parquet({_list(existing)}, union_by_name = true)"
                keys = ", ".join(f"{_lit(t.isoformat(sep=' '))}::TIMESTAMP" for t in wanted)
                where = f"CAST(timestamp AS TIMESTAMP) IN ({keys})"
                n = self._read_or_refuse(
                    ticker, existing, lambda rows=rows, where=where: self._count(rows, where)
                )
                if not n:
                    continue
                query = (
                    f"SELECT {_TYPED_FILE_COLS} FROM {rows} WHERE NOT ({where}) ORDER BY timestamp"
                )
                self._write_file(query, part / PART_FILE)
                for path in existing:
                    if path.name != PART_FILE:
                        self._retry_io(path.unlink)
                removed += n
                self._partition_written(interval.code, ticker, year)
        return removed

    def _count(self, rows: str, where: str) -> int:
        return int(fetch_scalar(self._con, f"SELECT COUNT(*) FROM {rows} WHERE {where}"))

    def aggregate(
        self, ticker: str, source: Interval, target: Interval, *, skip: Sequence[datetime] = ()
    ) -> int:
        self._check_writable()
        files = sorted(self.series_dir(source.code, ticker).glob("year=*/*.parquet"))
        if not files:
            return 0
        before = self.count(ticker, target.code)
        self.upsert_query(_aggregate_sql(f"read_parquet({_list(files)})", ticker, target, skip))
        return self.count(ticker, target.code) - before

    def upsert_query(self, sql: str) -> None:
        """Upsert the rows of ``sql`` (a SELECT with the bar columns, key
        unique within it) — e.g. a copy from another bar relation."""
        self._check_writable()
        typed = (
            f"SELECT CAST(ticker AS VARCHAR) AS ticker, CAST(interval AS VARCHAR) AS interval, "
            f"{_TYPED_FILE_COLS}, 0 AS _ord FROM ({sql})"
        )
        with self._stage(typed) as stage:
            self._write_stage(stage, [])

    def export_partitions(
        self,
        target_root: str | Path,
        *,
        tickers: Iterable[str] | None = None,
        end: date | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        workers: int = 1,
    ) -> int:
        """Copy partitions (of ``tickers``, all when None) into a new store
        at ``target_root``, keeping only bars before the day after ``end``.
        ``on_progress(done, total)`` is called with the partition files
        listed, then after each series (a backup's progress and cancel
        checkpoint: it may raise to stop the export). ``workers`` links
        that many series at once (not with ``end``, which rewrites files).

        Whole partitions are hard-linked when the file system allows it
        (copied otherwise); writers never modify a file in place, so the
        copy does not change when the source is written later. Each series
        is exported under its writer lock, so a concurrent multi-year
        upsert is seen entirely or not at all. Returns the files written."""
        target = ParquetBarStore(target_root, self._con, lock_timeout=self.lock_timeout)
        target.ensure_layout()
        cutoff = None if end is None else datetime(end.year, end.month, end.day) + timedelta(days=1)
        by_series: dict[tuple[str, str], list[Path]] = {}
        for path in self.files(tickers=tickers):
            interval, ticker, _ = _partition_of(path)
            by_series.setdefault((interval, ticker), []).append(path)
        done, total = 0, sum(len(paths) for paths in by_series.values())
        if on_progress is not None:
            on_progress(0, total)

        def export_series(interval: str, ticker: str, paths: list[Path]) -> int:
            count = 0
            with self._series_lock(interval, ticker, required=False):
                for path in paths:
                    year = _partition_of(path)[2]
                    if end is not None and year > end.year:
                        continue
                    dst = target.root / path.relative_to(self.root)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if cutoff is not None and year == end.year:
                        query = (
                            f"SELECT {_FILE_COLS} FROM read_parquet({_lit(path.as_posix())}) "
                            f"WHERE timestamp < {_lit(cutoff.isoformat(sep=' '))}::TIMESTAMP "
                            f"ORDER BY timestamp"
                        )
                        # a copy for one run or one backup, made again if lost
                        target._write_file(query, dst, flush=False)
                    else:
                        _link_or_copy(path, dst)
                    count += 1
            return count

        series = sorted(by_series.items())
        written = 0
        if end is not None or workers <= 1:
            # A cut-off rewrites files through the one DuckDB connection.
            for (interval, ticker), paths in series:
                written += export_series(interval, ticker, paths)
                done += len(paths)
                if on_progress is not None:
                    on_progress(done, total)
            return written
        # Linking is file-system bound: several series at once, a bounded
        # window of them in flight, progress and cancel on this thread.
        pending: dict[Future[int], int] = {}
        todo = iter(series)
        with ThreadPoolExecutor(workers, thread_name_prefix="bars-export") as pool:
            try:
                while True:
                    while len(pending) < workers * 4:
                        item = next(todo, None)
                        if item is None:
                            break
                        (interval, ticker), paths = item
                        pending[pool.submit(export_series, interval, ticker, paths)] = len(paths)
                    if not pending:
                        break
                    finished, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for future in finished:
                        done += pending.pop(future)
                        written += future.result()
                    if on_progress is not None:
                        on_progress(done, total)
            except BaseException:
                for future in pending:
                    future.cancel()
                raise
        return written

    # ---- internals ---------------------------------------------------------------

    def _partition_written(self, interval: str, ticker: str, year: int) -> None:
        """Tell the listener right after the file is replaced: a later year
        of the same write may fail, and this one stays replaced."""
        if self.listener is not None:
            self.listener.partitions_written(interval, ticker, [year])

    @contextmanager
    def _notify_done(self) -> Iterator[None]:
        """Tell the listener a write call ended, also when it failed part
        way: the partitions already replaced stay replaced."""
        try:
            yield
        finally:
            if self.listener is not None:
                self.listener.write_done()

    def _check_writable(self) -> None:
        if self.read_only:
            raise duckdb.InvalidInputException(
                f"bar store {self.root} is read-only; writes are refused"
            )

    @contextmanager
    def _stage(self, select_sql: str) -> Iterator[str]:
        name = f"_bars_stage_{uuid.uuid4().hex}"
        self._con.execute(f"CREATE TEMP TABLE {name} AS {select_sql}")
        try:
            nulls = fetch_scalar(
                self._con,
                f"SELECT COUNT(*) FROM {name} "
                "WHERE ticker IS NULL OR interval IS NULL OR timestamp IS NULL",
            )
            if nulls:
                raise duckdb.ConstraintException(
                    "NOT NULL constraint failed: bars.ticker, bars.timestamp and "
                    "bars.interval must be set"
                )
            yield name
        finally:
            self._con.execute(f"DROP TABLE IF EXISTS {name}")

    def _write_stage(self, stage: str, landed: list[_Partition]) -> None:
        """Rewrite every partition ``stage`` has rows for, adding each to
        ``landed`` once its file is replaced."""
        groups = self._con.execute(
            f"SELECT DISTINCT interval, ticker, year(timestamp) FROM {stage} ORDER BY ALL"
        ).fetchall()
        by_series: dict[tuple[str, str], list[int]] = {}
        for interval, ticker, year in groups:
            by_series.setdefault((interval, ticker), []).append(int(year))
        self.ensure_layout()
        with self._notify_done():
            for (interval, ticker), years in by_series.items():
                self._check_case(interval, ticker)
                with self._series_lock(interval, ticker, required=True):
                    for year in years:
                        self._rewrite_partition(stage, interval, ticker, year)
                        landed.append((interval, ticker, year))
                        self._partition_written(interval, ticker, year)

    def _rewrite_partition(self, stage: str, interval: str, ticker: str, year: int) -> None:
        part = self.partition_dir(interval, ticker, year)
        part.mkdir(parents=True, exist_ok=True)
        for stale in part.glob("*.tmp"):
            _unlink_quietly(stale)
        existing = sorted(part.glob("*.parquet"))
        new_rows = (
            f"SELECT {_FILE_COLS}, 1 AS _src, _ord FROM {stage} "
            f"WHERE interval = {_lit(interval)} AND ticker = {_lit(ticker)} "
            f"AND year(timestamp) = {int(year)}"
        )
        target = part / PART_FILE
        try:
            self._merge(existing, new_rows, interval, ticker, target)
        except BarPartitionDamaged as exc:
            if not self._brings_whole_year(new_rows, interval, ticker, year):
                raise
            kept = [self._keep_damaged(path) for path in exc.files]
            readable = [path for path in existing if path not in exc.files]
            self._merge(readable, new_rows, interval, ticker, target)
            _log.warning(
                "bars.damaged_partition_replaced",
                ticker=ticker,
                interval=interval,
                year=year,
                kept=[str(path) for path in kept],
            )
        for path in existing:
            if path.name != PART_FILE:
                self._retry_io(path.unlink)

    def _merge(
        self, existing: list[Path], new_rows: str, interval: str, ticker: str, target: Path
    ) -> None:
        """Write the bars of ``existing`` and ``new_rows`` to ``target``, the
        new ones winning."""
        source = new_rows
        if existing:
            old_rows = (
                f"SELECT {_TYPED_FILE_COLS}, 0 AS _src, 0 AS _ord "
                f"FROM read_parquet({_list(existing)}, union_by_name = true)"
            )
            source = f"{old_rows} UNION ALL {new_rows}"
        merged = (
            f"SELECT {_FILE_COLS} FROM ({source}) "
            "QUALIFY row_number() OVER (PARTITION BY timestamp ORDER BY _src DESC, _ord DESC) = 1 "
            "ORDER BY timestamp"
        )
        sink = self.revision_sink
        changed: pd.DataFrame | None = None
        if existing:
            if sink is not None:
                changed = self._read_or_refuse(
                    ticker, existing, lambda: self._changed(existing, new_rows, interval, ticker)
                )
            self._read_or_refuse(ticker, existing, lambda: self._write_file(merged, target))
        else:
            self._write_file(merged, target)
        if sink is not None and changed is not None and not changed.empty:
            sink(changed)  # only once the new values are stored

    def _brings_whole_year(self, new_rows: str, interval: str, ticker: str, year: int) -> bool:
        """Whether ``new_rows`` stand for the whole partition the index has on
        record: from its first bar to its last, with nearly as many bars.
        Without a record nobody can tell, so the answer is no."""
        held = None if self.listener is None else self.listener.held(interval, ticker, year)
        if held is None:
            return False
        first, last, rows = held
        row = self._con.execute(
            "SELECT MIN(timestamp), MAX(timestamp), COUNT(DISTINCT timestamp) FILTER "
            f"(WHERE timestamp BETWEEN ? AND ?) FROM ({new_rows})",
            [first, last],
        ).fetchall()[0]
        if row[0] is None:
            return False
        return row[0] <= first and row[1] >= last and row[2] >= _WHOLE_YEAR_SHARE * rows

    def _keep_damaged(self, path: Path) -> Path:
        """Keep a damaged file under :data:`DAMAGED_DIR` (no reader looks
        there), so its bars can still be recovered by hand."""
        folder = self.root / DAMAGED_DIR / path.parent.relative_to(self.root)
        folder.mkdir(parents=True, exist_ok=True)
        kept = folder / f"{path.name}.{uuid.uuid4().hex}.bad"
        _link_or_copy(path, kept)
        return kept

    def _changed(
        self, existing: list[Path], new_rows: str, interval: str, ticker: str
    ) -> pd.DataFrame:
        """Stored bars of one partition the batch changes (see
        ``store/bar_revisions.py``), read before the partition is rewritten."""
        old = f"(SELECT {_TYPED_FILE_COLS} FROM read_parquet({_list(existing)}, union_by_name = true))"
        new = (
            f"(SELECT * FROM ({new_rows}) QUALIFY row_number() OVER "
            "(PARTITION BY timestamp ORDER BY _ord DESC) = 1)"
        )
        changed = self._con.execute(changed_rows_sql(old, new, keys=("timestamp",))).fetchdf()
        changed.insert(0, "ticker", ticker)
        changed.insert(2, "interval", interval)
        return changed

    def _write_file(self, query: str, target: Path, *, flush: bool = True) -> None:
        """Write ``query`` to a temp file beside ``target``, then atomically
        move it over ``target``. With ``flush`` its content is on the disk
        first: the rename alone may survive a power cut that the content
        does not."""
        tmp = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            self._con.execute(
                f"COPY ({query}) TO {_lit(tmp.as_posix())} (FORMAT parquet, COMPRESSION zstd)"
            )
            if flush:
                _flush(tmp)
            self._retry_io(lambda: os.replace(tmp, target))
        except BaseException:
            _unlink_quietly(tmp)
            raise

    def _retry_io(self, op: Any) -> None:
        """Run a rename / delete, retrying while Windows reports the file
        open elsewhere (a reader mid-query), up to ``lock_timeout``."""
        deadline = time.monotonic() + self.lock_timeout
        delay = 0.005
        while True:
            try:
                op()
                return
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(delay)
                delay = min(delay * 2, 0.1)

    def _check_case(self, interval: str, ticker: str) -> None:
        """Refuse a ticker that differs only by case from a stored series:
        case-insensitive file systems cannot keep both.

        Never lists the interval directory per write (P49): it holds one
        directory per series (327,000 on the owner's lake, and one cold
        listing took 474 s on a busy disk). An existing series is checked
        by its own path. A new one needs no listing where the file system
        ignores case (the path check already saw any other spelling);
        elsewhere the names are listed once per store and kept current."""
        series = self.series_dir(interval, ticker)
        parent = series.parent
        exists = series.is_dir()
        if exists and os.name == "nt":
            # realpath returns the spelling stored on disk
            stored = os.path.basename(os.path.realpath(series))
            if stored != series.name:
                self._refuse_case(ticker, stored)
            return
        insensitive = self._ignores_case()
        if exists and not insensitive:
            return
        if not exists and insensitive:
            return
        if not parent.is_dir():
            return
        names = self._series_names.get(parent)
        if names is None:
            names = {n.casefold(): n for n in os.listdir(parent)}
            self._series_names[parent] = names
        stored = names.get(series.name.casefold())
        if stored is not None and stored != series.name:
            self._refuse_case(ticker, stored)
        names[series.name.casefold()] = series.name

    def _ignores_case(self) -> bool:
        """Whether the store's file system treats names case-insensitively
        (probed once on the store's own root)."""
        if self._case_insensitive is None:
            flipped = self.root.parent / self.root.name.swapcase()
            self._case_insensitive = flipped.name != self.root.name and flipped.is_dir()
        return self._case_insensitive

    @staticmethod
    def _refuse_case(ticker: str, stored: str) -> None:
        raise TickerCaseClashError(
            f"ticker {ticker!r} differs only by case from the stored series {stored!r}; "
            "the Parquet bar store cannot keep both on case-insensitive file systems"
        )

    @contextmanager
    def _series_lock(self, interval: str, ticker: str, *, required: bool) -> Iterator[None]:
        path = (
            self.root
            / _LOCK_DIR
            / f"interval={_encode(interval)}"
            / f"ticker={_encode(ticker)}.lock"
        )
        lock = FileLock(path, timeout=self.lock_timeout)
        try:
            lock.acquire()
        except TimeoutError:
            raise
        except OSError:
            # A reader exporting from a store it cannot write to.
            if required:
                raise
            yield
            return
        try:
            yield
        finally:
            lock.release()


# ---- helpers -------------------------------------------------------------------


def _lit(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _unique(tickers: Iterable[str]) -> list[str]:
    if isinstance(tickers, str):
        tickers = [tickers]
    return list(dict.fromkeys(str(t) for t in tickers))


def _code(interval: str | Interval) -> str:
    return interval.code if isinstance(interval, Interval) else str(interval)


def _rows_in(frame: pd.DataFrame, partitions: Iterable[_Partition]) -> pd.DataFrame:
    """The rows of ``frame`` (columns :data:`BAR_COLUMNS`) that belong to
    ``partitions``. A partition's year is the UTC year of its bars."""
    years = pd.to_datetime(frame["timestamp"], utc=True).dt.year
    keys = zip(frame["interval"].astype(str), frame["ticker"].astype(str), years, strict=True)
    wanted = set(partitions)
    return masked(frame, np.array([key in wanted for key in keys], dtype=bool))


def _has_files(series: Path) -> bool:
    """Whether the series directory ``series`` exists under exactly its own
    name (not another ticker's that differs only by case) and holds at
    least one partition file. Newest year first: one listing in the usual
    case."""
    try:
        with os.scandir(series) as entries:
            years = sorted(
                (e.path for e in entries if e.name.startswith("year=") and e.is_dir()),
                reverse=True,
            )
    except (FileNotFoundError, NotADirectoryError):
        return False
    if not years or os.path.basename(os.path.realpath(series)) != series.name:
        return False
    for year in years:
        try:
            with os.scandir(year) as files:
                if any(f.name.endswith(".parquet") for f in files):
                    return True
        except OSError:
            continue
    return False


def _series_files(series: Path) -> list[Path]:
    """The partition files (``year=*/*.parquet``) of the series directory
    ``series``, empty when it does not exist under exactly its own name
    (not another ticker's that differs only by case, see :func:`_has_files`)."""
    try:
        with os.scandir(series) as entries:
            years = [e.path for e in entries if e.name.startswith("year=") and e.is_dir()]
    except (FileNotFoundError, NotADirectoryError):
        return []
    if not years or os.path.basename(os.path.realpath(series)) != series.name:
        return []
    out = []
    for year in years:
        try:
            with os.scandir(year) as files:
                out.extend(Path(f.path) for f in files if f.name.endswith(".parquet"))
        except OSError:
            continue
    return out


def _list(paths: Iterable[Path]) -> str:
    return "[" + ", ".join(_lit(p.as_posix()) for p in paths) + "]"


def _encode(value: str) -> str:
    """Percent-encode a partition value for a path segment. A trailing dot
    or space is encoded too: Windows strips them from file names."""
    encoded = quote(str(value), safe="-._~")
    if encoded.endswith("."):
        encoded = encoded[:-1] + "%2E"
    return encoded


def _partition_of(path: Path) -> tuple[str, str, int]:
    year_dir, ticker_dir, interval_dir = path.parent, path.parent.parent, path.parent.parent.parent
    return (
        unquote(interval_dir.name.split("=", 1)[1]),
        unquote(ticker_dir.name.split("=", 1)[1]),
        int(year_dir.name.split("=", 1)[1]),
    )


def _year_of(value: Any) -> int | None:
    """Calendar year (UTC) of a window bound, or None when unknown."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            try:
                value = value.astimezone(UTC)
            except (OverflowError, ValueError):
                return None
        return value.year
    if isinstance(value, date):
        return value.year
    try:
        ts = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC")
    return int(ts.year)


def _link_or_copy(src: Path, dst: Path) -> None:
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def _flush(path: Path) -> None:
    """Have the system put the content of ``path`` on the disk now."""
    with open(path, "r+b") as fh:
        os.fsync(fh.fileno())


def is_damaged(con: duckdb.DuckDBPyConnection, path: Path) -> bool | None:
    """Whether the bytes of ``path`` are there but do not decode, ``None``
    when they cannot be read at all."""
    try:
        with open(path, "rb") as fh:
            while fh.read(1 << 20):
                pass
    except OSError:
        return None
    try:
        con.execute(
            f"SELECT COUNT(*), SUM(hash({_FILE_COLS})) FROM read_parquet({_lit(path.as_posix())})"
        ).fetchall()
    except _PARQUET_READ_ERRORS:
        return True
    return False


def _unlink_quietly(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def bars_relation(lake: Any, tickers: Iterable[str], interval: str | Interval | None = None) -> str:
    """``lake.bars_for(tickers, interval)`` (see ``DuckDBLake.bars_for``),
    or the whole ``bars`` relation for a lake without it (test doubles).
    Callers keep their own ticker and interval filters, so both read the
    same rows."""
    bars_for = getattr(lake, "bars_for", None)
    return str(bars_for(tickers, interval)) if callable(bars_for) else "bars"


def read_without_damaged[T](
    lake: Any,
    tickers: Iterable[str],
    interval: str | Interval,
    read: Callable[[list[str]], T],
) -> tuple[T, list[str]]:
    """``read(tickers)`` for a query over the bars of many tickers. When a
    damaged bar file fails it, the tickers with one are left out, the query
    runs again for the rest, and their names come back with the result: the
    caller says what a ticker without readable bars means to it. A failure no
    damaged file explains is raised as it is."""
    names = _unique(tickers)
    try:
        return read(names), []
    except _PARQUET_READ_ERRORS:
        store = getattr(lake, "bar_store", None)
        if not isinstance(store, ParquetBarStore):
            raise
        damaged = sorted(store.damaged_files(names, interval))
        if not damaged:
            raise
    _log.error("bars.damaged_left_out", tickers=damaged, interval=_code(interval))
    return read([t for t in names if t not in set(damaged)]), damaged


def canonical_tickers(
    lake: Any, tickers: Iterable[str], interval: str | Interval = Interval.DAY_1
) -> dict[str, str]:
    """``{ticker: stored key}``: one canonical key per series. A ticker the
    lake stores under a spelling that differs only by case (a vendor that
    upper-cases ``CSRA_old.US`` to ``CSRA_OLD.US``) maps to that stored
    spelling: first a stored bar series of ``interval``, then an
    ``instruments`` id. An exact match always wins; a ticker the lake does
    not know maps to itself. Reads only."""
    wanted = _unique(tickers)
    if not wanted:
        return {}
    folded: dict[str, list[str]] = {}
    lower = sorted({t.lower() for t in wanted})
    for key in stored_series(lake, _code(interval), lower, fold_sql="lower(ticker)"):
        folded.setdefault(key.casefold(), []).append(key)
    rows = lake.con.execute(
        "SELECT id FROM instruments WHERE lower(id) = ANY(?) ORDER BY id", [lower]
    ).fetchall()
    instruments: dict[str, list[str]] = {}
    for (key,) in rows:
        instruments.setdefault(str(key).casefold(), []).append(str(key))
    out: dict[str, str] = {}
    for ticker in wanted:
        series = folded.get(ticker.casefold(), [])
        known = instruments.get(ticker.casefold(), [])
        if ticker in series or (not series and ticker in known):
            out[ticker] = ticker
        elif series:
            out[ticker] = sorted(series)[0]
        elif known:
            out[ticker] = known[0]
        else:
            out[ticker] = ticker
    return out


def prices_relation(lake: Any, tickers: Iterable[str]) -> str:
    """``lake.prices_for(tickers)``, or the whole ``prices`` view for a
    lake without it; see :func:`bars_relation`."""
    prices_for = getattr(lake, "prices_for", None)
    return str(prices_for(tickers)) if callable(prices_for) else "prices"
