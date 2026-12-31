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
from typing import Any, Literal

from stonks.core.text import fold_search
from stonks.logging import get_logger
from stonks.store.migration_files import migration_files
from stonks.store.migration_names import check_names

_log = get_logger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations_sqlite"

#: How long a connection waits for another one's write lock before
#: ``database is locked``. The API, the scheduler and the tick all write.
BUSY_TIMEOUT_SECONDS = 10.0
#: How often a first open asks again for a file another connection holds.
_WAL_RETRY_SECONDS = 0.02

#: A query slower than this is logged with its text and thread (P49): a
#: wait on another connection's write lock or a cold read from a busy disk
#: shows up in the log instead of as a silent stall.
SLOW_QUERY_SECONDS = 1.0
#: How many slow queries the process keeps for the health report.
SLOW_QUERY_KEEP = 100

#: A ``transaction()`` that holds the write lock longer than this is logged
#: with its thread and first statement (performance plan row 2): the slow
#: query log names only the waiter, this names the holder.
LOCK_HOLD_WARN_SECONDS = 0.5

#: How hard a connection syncs its commits. ``"full"`` (the default) syncs
#: the WAL inside every commit. ``"normal"`` syncs at checkpoints only: in
#: WAL mode a power cut can lose the last few commits, an app crash never
#: does. Only background connections (job progress and heartbeats,
#: notifications, backfill units, scheduler runs, session touches) use
#: ``"normal"``. Tick, order and ledger connections keep ``"full"``.
Durability = Literal["full", "normal"]
_SYNCHRONOUS: dict[Durability, str] = {"full": "FULL", "normal": "NORMAL"}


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


class StateLockTimeout(sqlite3.OperationalError):
    """A statement waited ``BUSY_TIMEOUT_SECONDS`` for another connection's
    write lock and gave up (REQ-QUAL-RES-4). Still an ``OperationalError``,
    so existing handlers match it. ``statement`` is the SQL text that
    waited, never its parameters. The API answers it with 503 and
    ``Retry-After`` (``stonks.store.busy``)."""

    def __init__(self, message: str, *, statement: str) -> None:
        super().__init__(message)
        self.statement = statement


def _is_locked(exc: sqlite3.OperationalError) -> bool:
    text = str(exc).lower()
    return "database is locked" in text or "database table is locked" in text


class _LockLoggingConnection(sqlite3.Connection):
    """A connection whose lock timeouts say which statement waited: the
    wait is logged with the statement and thread, and raised as
    :class:`StateLockTimeout`. While :meth:`SqliteState.transaction` holds
    the write lock it also keeps the first statement run inside it, so a
    long hold can name what it was doing."""

    #: True between ``BEGIN IMMEDIATE`` and its end in ``transaction()``.
    _holding: bool = False
    #: The first statement run while holding, or ``None``.
    _first_statement: str | None = None

    def _note(self, sql: str) -> None:
        if self._holding and self._first_statement is None:
            self._first_statement = sql

    def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:  # type: ignore[override]
        self._note(sql)
        started = time.perf_counter()
        try:
            return super().execute(sql, parameters)
        except StateLockTimeout:
            raise
        except sqlite3.OperationalError as exc:
            if not _is_locked(exc):
                raise
            raise _lock_timeout(exc, sql, started) from exc

    def executemany(self, sql: str, parameters: Any, /) -> sqlite3.Cursor:  # type: ignore[override]
        self._note(sql)
        started = time.perf_counter()
        try:
            return super().executemany(sql, parameters)
        except StateLockTimeout:
            raise
        except sqlite3.OperationalError as exc:
            if not _is_locked(exc):
                raise
            raise _lock_timeout(exc, sql, started) from exc

    def enter_wal(self, wait_seconds: float) -> None:
        """Switch the file to WAL, waiting for a connection that holds it.
        SQLite does not apply its busy timeout when a new file is switched
        while another connection writes to it, so two first opens at once
        would fail one of them on the spot."""
        sql = "PRAGMA journal_mode=WAL"
        started = time.perf_counter()
        while True:
            try:
                super().execute(sql)
                return
            except sqlite3.OperationalError as exc:
                if not _is_locked(exc):
                    raise
                if time.perf_counter() - started >= wait_seconds:
                    raise _lock_timeout(exc, sql, started) from exc
            time.sleep(_WAL_RETRY_SECONDS)


def _lock_timeout(exc: sqlite3.OperationalError, sql: str, started: float) -> StateLockTimeout:
    text = " ".join(sql.split())[:200]
    seconds = round(time.perf_counter() - started, 3)
    _log.warning(
        "state.lock_timeout",
        query=text,
        seconds=seconds,
        thread=threading.current_thread().name,
    )
    return StateLockTimeout(str(exc), statement=text)


def _fold(value: object) -> str | None:
    return None if value is None else fold_search(str(value))


class SqliteState:
    def __init__(self, path: str | Path, *, durability: Durability = "full"):
        """``durability`` sets how hard commits sync (see :data:`Durability`).
        Keep the default unless every write on this connection is
        background bookkeeping that may be lost on a power cut."""
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._con: _LockLoggingConnection | None = sqlite3.connect(
            str(self._path),
            isolation_level=None,  # autocommit; explicit BEGIN when we want a tx
            detect_types=sqlite3.PARSE_DECLTYPES,
            timeout=BUSY_TIMEOUT_SECONDS,
            factory=_LockLoggingConnection,
        )
        self._con.row_factory = sqlite3.Row
        self._con.enter_wal(BUSY_TIMEOUT_SECONDS)
        # SQLite folds the case of ASCII alone: `fold(name) LIKE ?` with a folded
        # pattern finds a Greek or an accented name as people type it.
        self._con.create_function("fold", 1, _fold, deterministic=True)
        self._con.execute("PRAGMA foreign_keys=ON")
        self._con.execute(f"PRAGMA synchronous={_SYNCHRONOUS[durability]}")

    def __enter__(self) -> SqliteState:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    @property
    def path(self) -> Path:
        """The state file (lock files that guard it sit next to it)."""
        return self._path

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
        files = migration_files(MIGRATIONS_DIR)
        self._reconcile_renumbered_072()
        applied = self._applied_names()
        # A number applied from another file is refused before anything runs
        # (review finding 5); rows from before names were kept get this
        # release's name.
        stems = {version: path.stem for version, path in files}
        for version, stem in check_names("state", applied, stems):
            self.con.execute(
                "UPDATE schema_migrations SET name = ? WHERE version = ?", [stem, version]
            )
        self.con.commit()
        for version, path in files:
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

    def _reconcile_renumbered_072(self) -> None:
        """Fix the version rows of DBs migrated while two files shared 072.

        PR #121 shipped ``072_gateway_readonly_stage`` and PR #116 shipped
        ``072_assistant_chat`` plus ``073_assistant_queue_edit_hold``. They
        are now 072 gateway, 073 chat and 074 edit hold (renamed in #144).
        Older code recorded 72 (and maybe 73) for whichever of them ran: the
        gateway stage (#121), the chat and the hold (#116), or the chat alone
        (main between #116 and #144, where the gateway file failed on the
        duplicate row and rolled back). After the bare rename such a DB would
        rerun the chat as 073 or the hold as 074 and fail at startup on a
        duplicate column, or never get the gateway stage. The chat migration
        rebuilds tables and adds columns, so it cannot run twice. Instead
        each of the three rows is set from the schema the migration leaves
        behind, and the loop then applies whatever is really missing.

        Only a DB whose newest row is 72 to 74 is touched: once a later
        migration is recorded, the rows are right and later schema changes
        must not be read as these fingerprints."""
        applied = {row[0] for row in self.con.execute("SELECT version FROM schema_migrations")}
        if not applied or max(applied) not in (72, 73, 74):
            return
        live_stage_sql = self.con.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='live_stage_changes'"
        ).fetchone()
        done = {
            72: bool(live_stage_sql and "gateway_readonly" in live_stage_sql[0]),
            73: "active_leaf_id" in self._columns("assistant_conversations"),
            74: "editing_until" in self._columns("assistant_queue"),
        }
        # The schema is the truth for these three rows: a name recorded by
        # a checkout that used the old numbers is cleared, and migrate()
        # names them after this release's files.
        if "name" in self._columns("schema_migrations"):
            with self.transaction():
                self.con.execute(
                    "UPDATE schema_migrations SET name = NULL WHERE version IN (72, 73, 74)"
                )
        if all((v in applied) == ok for v, ok in done.items()):
            return
        applied_at = datetime.now(UTC).isoformat(timespec="seconds")
        with self.transaction():
            for version, ok in done.items():
                if ok and version not in applied:
                    self.con.execute(
                        "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                        [version, applied_at],
                    )
                elif not ok and version in applied:
                    self.con.execute("DELETE FROM schema_migrations WHERE version = ?", [version])
        _log.warning(
            "state_migrations_renumbered",
            was=sorted(v for v in done if v in applied),
            now=sorted(v for v, ok in done.items() if ok),
        )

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
        """Applied migrations as file stems (``"081_drain"``), or the bare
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
    def background_writes(self) -> Iterator[None]:
        """Run background bookkeeping writes (a session touch) with
        ``synchronous=NORMAL`` on a connection that is otherwise ``FULL``,
        then put the old level back. Inside an open transaction the level
        cannot change, so the writes keep the transaction's level."""
        if self.con.in_transaction:
            yield
            return
        before = int(self.con.execute("PRAGMA synchronous").fetchone()[0])
        self.con.execute("PRAGMA synchronous=NORMAL")
        try:
            yield
        finally:
            if not self.con.in_transaction:
                self.con.execute(f"PRAGMA synchronous={before}")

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

        A hold longer than ``LOCK_HOLD_WARN_SECONDS`` (from the lock taken
        to the COMMIT or ROLLBACK done) is logged as ``state.lock_held``
        with the thread and the first statement, so the holder behind
        another connection's ``state.slow_query`` has a name.
        """
        if self.con.in_transaction:
            yield
            return
        con = self.con
        con.execute("BEGIN IMMEDIATE")
        held_from = time.perf_counter()
        tracked = con if isinstance(con, _LockLoggingConnection) else None
        if tracked is not None:
            tracked._holding = True
            tracked._first_statement = None

        def release() -> str | None:
            # the first statement, read before COMMIT or ROLLBACK runs
            if tracked is None:
                return None
            first = tracked._first_statement
            tracked._holding = False
            tracked._first_statement = None
            return first

        try:
            yield
        except BaseException:
            first = release()
            try:
                if con.in_transaction:
                    con.execute("ROLLBACK")
            finally:
                _warn_if_held(held_from, first, "rollback")
            raise
        first = release()
        try:
            con.execute("COMMIT")
        finally:
            _warn_if_held(held_from, first, "commit")

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        """Reads that must agree with each other: all of them see the file as
        the first one did. Unlike :meth:`transaction` it takes no write lock,
        so it neither waits for a writer nor holds one up. Never write
        inside it. Joins a transaction that is already open."""
        if self.con.in_transaction:
            yield
            return
        con = self.con
        con.execute("BEGIN")
        try:
            yield
        finally:
            if con.in_transaction:
                con.execute("ROLLBACK")


def _warn_if_held(held_from: float, first: str | None, outcome: str) -> None:
    """Log a write lock held past ``LOCK_HOLD_WARN_SECONDS``: its thread and
    first statement name the holder that other connections waited on."""
    seconds = time.perf_counter() - held_from
    if seconds >= LOCK_HOLD_WARN_SECONDS:
        _log.warning(
            "state.lock_held",
            seconds=round(seconds, 3),
            thread=threading.current_thread().name,
            first_statement=" ".join(first.split())[:200] if first else None,
            outcome=outcome,
        )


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
