"""SQLite-backed transactional state store.

This is a **thin foundation**: connection management, SQL migrations, table
introspection, and a generic query surface. Higher-level domain methods
(e.g. ``register_strategy``, ``place_order``) live with the blocks that own
those tables (registry, execution, production), not here.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections import deque
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.store.migration_names import check_names, files_by_number, renumber_legacy

_log = get_logger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations_sqlite"

#: How long a connection waits for another one's write lock before
#: ``database is locked``. The API, the scheduler and the tick all write.
BUSY_TIMEOUT_SECONDS = 10.0

#: A query slower than this is logged with its text and thread (P49): a
#: wait on another connection's write lock or a cold read from a busy disk
#: shows up in the log instead of as a silent stall.
SLOW_QUERY_SECONDS = 1.0
#: How many slow queries the process keeps for the health report.
SLOW_QUERY_KEEP = 100


@dataclass(frozen=True)
class SlowQuery:
    #: Wall clock time (``time.time()``) the query finished.
    at: float
    seconds: float
    query: str
    thread: str


class SlowQueryLog:
    """The process's last ``SLOW_QUERY_KEEP`` slow state queries, so the
    health report can say the state database is slow (P49)."""

    def __init__(self, keep: int) -> None:
        self._lock = threading.Lock()
        self._items: deque[SlowQuery] = deque(maxlen=keep)

    def record(self, query: str, seconds: float, thread: str) -> None:
        with self._lock:
            self._items.append(SlowQuery(time.time(), seconds, query, thread))

    def since(self, at: float) -> list[SlowQuery]:
        with self._lock:
            return [q for q in self._items if q.at >= at]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


SLOW_QUERIES = SlowQueryLog(SLOW_QUERY_KEEP)


def recent_slow_queries(*, within_seconds: float, now: float | None = None) -> list[SlowQuery]:
    """Slow state queries of this process that finished in the last
    ``within_seconds``, oldest first."""
    return SLOW_QUERIES.since((time.time() if now is None else now) - within_seconds)


class SqliteState:
    def __init__(self, path: str | Path):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._con: sqlite3.Connection | None = sqlite3.connect(
            str(self._path),
            isolation_level=None,  # autocommit; explicit BEGIN when we want a tx
            detect_types=sqlite3.PARSE_DECLTYPES,
            timeout=BUSY_TIMEOUT_SECONDS,
        )
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA foreign_keys=ON")

    def __enter__(self) -> SqliteState:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    @property
    def con(self) -> sqlite3.Connection:
        if self._con is None:
            raise RuntimeError("SqliteState connection is closed")
        return self._con

    # ---- migrations --------------------------------------------------------

    def migrate(self) -> None:
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL, name TEXT)"
        )
        self._ensure_name_column()
        paths = sorted(MIGRATIONS_DIR.glob("*.sql"))
        applied = self._applied_names()
        # Rows from before names were kept may stand for a file main has
        # renumbered since; its schema tells which (migration_names.MOVED).
        drop, claim = renumber_legacy(applied, files_by_number(paths), self._probe)
        if drop or claim:
            with self.con:
                for version in drop:
                    self.con.execute("DELETE FROM schema_migrations WHERE version = ?", [version])
                for version, stem in claim:
                    self.con.execute(
                        "INSERT INTO schema_migrations (version, applied_at, name) VALUES (?, ?, ?)",
                        [version, datetime.now(UTC).isoformat(timespec="seconds"), stem],
                    )
            _log.warning("state.migrations_renumbered", dropped=drop, recorded=claim)
            applied = self._applied_names()
        # A number applied from another file is refused before anything runs
        # (review finding 5); rows from before names were kept get this
        # release's name.
        for version, stem in check_names("state", applied, files_by_number(paths)):
            self.con.execute(
                "UPDATE schema_migrations SET name = ? WHERE version = ?", [stem, version]
            )
        self.con.commit()
        for path in paths:
            version = int(path.stem.split("_", 1)[0])
            if version in applied:
                continue
            if not path.stem.replace("_", "").isalnum():  # pragma: no cover - our own files
                raise ValueError(f"unexpected migration file name {path.name!r}")
            # executescript() COMMITs any pending transaction before running,
            # so an outer BEGIN from Python wouldn't cover it. Instead the
            # BEGIN/COMMIT and the schema_migrations row go *inside* the
            # script: the migration and its version row land atomically, and
            # a failure part-way leaves neither (we ROLLBACK the open tx).
            # version is an int and the timestamp is ISO-8601, so inlining
            # them is safe.
            applied_at = datetime.now(UTC).isoformat(timespec="seconds")
            script = (
                "BEGIN;\n"
                f"{path.read_text(encoding='utf-8')}\n;\n"
                "INSERT INTO schema_migrations (version, applied_at, name) VALUES "
                f"({version}, '{applied_at}', '{path.stem}');\n"
                "COMMIT;\n"
            )
            try:
                self.con.executescript(script)
            except Exception:
                if self.con.in_transaction:
                    self.con.execute("ROLLBACK")
                raise

    def _probe(self, query: str) -> bool:
        return self.con.execute(query).fetchone() is not None

    def _columns(self, table: str) -> set[str]:
        return {row[1] for row in self.con.execute(f"PRAGMA table_info({table})")}

    def _ensure_name_column(self) -> None:
        if "name" not in self._columns("schema_migrations"):
            self.con.execute("ALTER TABLE schema_migrations ADD COLUMN name TEXT")
            self.con.commit()

    def _applied_names(self) -> dict[int, str | None]:
        if "name" not in self._columns("schema_migrations"):
            return {
                row[0]: None for row in self.con.execute("SELECT version FROM schema_migrations")
            }
        rows = self.con.execute("SELECT version, name FROM schema_migrations")
        return {row[0]: row[1] for row in rows}

    def applied_migration_names(self) -> list[str]:
        """Applied migrations as file stems (``"076_drain"``), or the bare
        number for a row from before names were kept."""
        if not self._has_table("schema_migrations"):
            return []
        return [name or str(version) for version, name in sorted(self._applied_names().items())]

    def applied_migrations(self) -> list[int]:
        if not self._has_table("schema_migrations"):
            return []
        return [
            row[0]
            for row in self.con.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]

    def _has_table(self, name: str) -> bool:
        row = self.con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]
        ).fetchone()
        return row is not None

    # ---- introspection + generic query surface -----------------------------

    def tables(self) -> list[str]:
        rows = self.con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        return [r[0] for r in rows]

    def count_rows(self, table: str) -> int:
        # Whitelist the name against sqlite_master so we can interpolate into
        # the SQL string safely even for CLI/config-sourced table names.
        known = set(self.tables())
        if table not in known:
            raise ValueError(f"unknown table {table!r}")
        row = self.con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        return int(row[0])

    def execute(self, query: str, params: Sequence[Any] | None = None) -> sqlite3.Cursor:
        started = time.perf_counter()
        cursor = self.con.execute(query, params or [])
        _warn_if_slow(query, started)
        return cursor

    def sql(self, query: str, params: Sequence[Any] | None = None) -> list[sqlite3.Row]:
        started = time.perf_counter()
        rows = self.con.execute(query, params or []).fetchall()
        _warn_if_slow(query, started)
        return rows

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group writes into one atomic unit: COMMIT on clean exit,
        ROLLBACK + re-raise on exception.

        Re-entrant: when a transaction is already open (an outer
        ``transaction()`` or an explicit BEGIN), the inner call joins it
        and the outermost owner keeps the COMMIT/ROLLBACK responsibility —
        an exception escaping the inner block rolls back everything once
        it reaches the outer one. Mirrors ``DuckDBLake.transaction()``.

        ``BEGIN IMMEDIATE`` takes the write lock up front. A deferred
        transaction that reads and then writes cannot upgrade its lock
        once another connection has committed (WAL): SQLite then fails at
        once with ``database is locked`` instead of waiting. Taking the lock
        first makes a concurrent writer wait (``busy_timeout``) instead.
        Any exit by exception, ``KeyboardInterrupt`` included, rolls back.
        """
        if self.con.in_transaction:
            yield
            return
        self.con.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            if self.con.in_transaction:
                self.con.execute("ROLLBACK")
            raise
        else:
            self.con.execute("COMMIT")


def _warn_if_slow(query: str, started: float) -> None:
    """Log a query that took longer than ``SLOW_QUERY_SECONDS`` (P49). A
    lock wait is still bounded by ``BUSY_TIMEOUT_SECONDS``; SQLite does not
    say which connection holds the lock, so the log names the waiter."""
    seconds = time.perf_counter() - started
    if seconds >= SLOW_QUERY_SECONDS:
        text = " ".join(query.split())[:200]
        thread = threading.current_thread().name
        SLOW_QUERIES.record(text, round(seconds, 3), thread)
        _log.warning("state.slow_query", query=text, seconds=round(seconds, 3), thread=thread)
