"""Small helpers for DuckDB's one-result-per-connection rule.

DuckDB 2.0 keeps the result of ``execute()`` open until it is read to the
end. While one is open, ``register``, ``unregister`` and ``append`` on that
connection fail with "connection has an unfinished result". A read such as
``con.execute(...).fetchone()`` leaves one open, so every frame Stonks
exposes to SQL goes through these helpers instead of calling the
connection directly.

``finish_pending`` runs the open result to its end without reading its
rows (``complete()``). It never cancels: ``abort()`` would fail an open
transaction after a statement that writes.

Memory caps. Every connection Stonks opens goes through
:func:`apply_limits` (the lake) or :func:`connect_memory` (scratch
in-memory databases). With ``[lake] duckdb_memory_limit`` set, that is the
``memory_limit``. Without it, DuckDB keeps the larger of its own default
(80 percent of RAM) and :data:`DEFAULT_MEMORY_FRACTION` of RAM: the
2026-12-08 incident was Python heap, so DuckDB is not squeezed by default.
``threads`` is set only when configured. A container's environment
(:class:`DuckLimits`) adds a spill folder and a hard cap: with both a
configured and an environment memory limit, the smaller one wins.

One owner per process. ``memory_limit`` belongs to a DuckDB database, and a
process shares one database per lake file across its connections, so the
value is process wide: the app sets it from ``[lake]`` at start
(:func:`configure_limits`), and the CLI backfill, which owns its process,
sets its own ``[ingest.backfill]`` values the same way. The in-app
backfill sets nothing, so it never fights the app's lake value.
"""

from __future__ import annotations

import os
import threading
import weakref
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass

import duckdb
import pandas as pd

from stonks.memory import is_size, size_bytes, total_ram_bytes

#: Without a setting, DuckDB may use at least this share of RAM (its own
#: default, 80 percent, wins when larger).
DEFAULT_MEMORY_FRACTION = 0.5
_limits_lock = threading.Lock()
_memory_limit: str = ""
_threads: int = 0

#: Environment variables that cap a lake's DuckDB (containers set them, so
#: DuckDB stays inside the container's memory limit and spills to disk).
MEMORY_LIMIT_ENV = "STONKS_DUCKDB_MEMORY_LIMIT"
TEMP_DIR_ENV = "STONKS_DUCKDB_TEMP_DIRECTORY"
THREADS_ENV = "STONKS_DUCKDB_THREADS"


@dataclass(frozen=True)
class DuckLimits:
    """DuckDB's memory limit (``"6GB"``), spill folder and thread count.
    None keeps DuckDB's own default."""

    memory_limit: str | None = None
    temp_directory: str | None = None
    threads: int | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> DuckLimits:
        """Read the limits from :data:`MEMORY_LIMIT_ENV`, :data:`TEMP_DIR_ENV`
        and :data:`THREADS_ENV`. A malformed value raises ``ValueError``."""
        env = os.environ if environ is None else environ
        memory = (env.get(MEMORY_LIMIT_ENV) or "").strip() or None
        if memory is not None and not is_size(memory):
            raise ValueError(f"{MEMORY_LIMIT_ENV} must be a size such as 6GB, got {memory!r}")
        temp = (env.get(TEMP_DIR_ENV) or "").strip() or None
        raw_threads = (env.get(THREADS_ENV) or "").strip()
        threads: int | None = None
        if raw_threads:
            try:
                threads = int(raw_threads)
            except ValueError:
                threads = 0
            if threads < 1:
                raise ValueError(f"{THREADS_ENV} must be a whole number of 1 or more")
        return cls(memory_limit=memory, temp_directory=temp, threads=threads)


def configure_limits(memory_limit: str = "", threads: int = 0) -> None:
    """Set the ``memory_limit`` (a size like ``"4GB"``; empty: DuckDB's
    default or half of RAM, the larger) and ``threads`` (0: DuckDB's
    default) of every later connection in this process."""
    global _memory_limit, _threads
    text = memory_limit.strip()
    if text and not is_size(text):
        raise ValueError(f"duckdb memory limit {memory_limit!r} is not a size like 8GB")
    if threads < 0:
        raise ValueError(f"duckdb threads must be 0 or more, got {threads}")
    with _limits_lock:
        _memory_limit, _threads = text, int(threads)


def memory_limit() -> str | None:
    """The configured ``memory_limit``, or ``None`` when none is set (the
    default then applies, see :func:`apply_limits`)."""
    return _memory_limit or None


def _floor_bytes() -> int | None:
    total = total_ram_bytes()
    return int(total * DEFAULT_MEMORY_FRACTION) if total else None


def _smaller(a: str, b: str) -> str:
    sa, sb = size_bytes(a), size_bytes(b)
    if sa is None or sb is None:
        return a
    return a if sa <= sb else b


def process_limits() -> DuckLimits:
    """The limits a connection takes: the configured process values and the
    container's environment. With both a configured and an environment
    memory limit, the smaller one wins (the container's is a hard cap)."""
    env = DuckLimits.from_env()
    memory = _memory_limit or None
    if env.memory_limit is not None:
        memory = env.memory_limit if memory is None else _smaller(memory, env.memory_limit)
    threads = _threads or env.threads
    return DuckLimits(memory_limit=memory, temp_directory=env.temp_directory, threads=threads)


def apply_limits(con: duckdb.DuckDBPyConnection, limits: DuckLimits | None = None) -> None:
    """Set the memory limit, spill folder and threads on ``con``. Both are
    per database, so this caps every connection to the same file.

    With explicit ``limits`` only those are set. Without them the process
    limits apply (:func:`process_limits`), and with no memory limit at all
    the connection keeps DuckDB's value unless half of RAM is larger."""
    lim = process_limits() if limits is None else limits
    if lim.memory_limit is not None:
        con.execute(f"SET memory_limit = '{lim.memory_limit}'")
    elif limits is None:
        floor = _floor_bytes()
        # fetchall reads the result to its end (the one-result rule above)
        rows = con.execute("SELECT current_setting('memory_limit')").fetchall()
        current = size_bytes(str(rows[0][0])) if rows else None
        if floor and current is not None and floor > current:
            con.execute(f"SET memory_limit = '{floor // 2**20}MiB'")
    if lim.temp_directory is not None:
        quoted = lim.temp_directory.replace("'", "''")
        con.execute(f"SET temp_directory = '{quoted}'")
    if lim.threads is not None:
        con.execute(f"SET threads = {int(lim.threads)}")


def connect_memory() -> duckdb.DuckDBPyConnection:
    """A scratch in-memory DuckDB database with the memory caps applied
    (use instead of a bare ``duckdb.connect()``)."""
    con = duckdb.connect()
    try:
        apply_limits(con)
    except BaseException:
        con.close()
        raise
    track(con)
    return con


# What DuckDB holds. DuckDB keeps the blocks it reads in its buffer pool
# after a query ends, up to its own ``memory_limit``, and that cache counts
# in the process's private bytes. The job memory guard leaves it out
# (app/memory_guard.py): DuckDB is capped by its limit, the Python heap is
# not. Connections are held weakly, so tracking never keeps a lake open.
_tracked_lock = threading.Lock()
_tracked: dict[str, list[weakref.ref[duckdb.DuckDBPyConnection]]] = {}
_HELD_SQL = "SELECT coalesce(sum(memory_usage_bytes), 0) FROM duckdb_memory()"


def track(con: duckdb.DuckDBPyConnection, key: str | None = None) -> None:
    """Remember ``con`` so :func:`duckdb_held_bytes` reads its database.
    ``key`` names the database (a lake file's path): connections with one
    key share one database in this process, so it counts once. ``None`` is
    a private in-memory database."""
    name = key or f"memory:{id(con)}"
    with _tracked_lock:
        _prune()
        _tracked.setdefault(name, []).append(weakref.ref(con))


def _prune() -> None:
    """Drop dropped connections (under ``_tracked_lock``). No weakref
    callback: one could run inside the lock during garbage collection."""
    for name in list(_tracked):
        live = [ref for ref in _tracked[name] if ref() is not None]
        if live:
            _tracked[name] = live
        else:
            del _tracked[name]


def untrack(key: str) -> None:
    """Forget every connection tracked under ``key``."""
    with _tracked_lock:
        _tracked.pop(key, None)


def duckdb_held_bytes() -> int:
    """Bytes DuckDB reports it holds in memory (``duckdb_memory()``), summed
    over the open databases of this process, each counted once. A database
    that cannot be read (closed, failing) counts zero, so the reading only
    errs low. Safe from any thread: it reads through a new cursor, which
    does not wait for a query running on the connection."""
    with _tracked_lock:
        _prune()
        groups = [list(refs) for refs in _tracked.values()]
    total = 0
    for refs in groups:
        for ref in refs:
            con = ref()
            if con is None:
                continue
            try:
                cur = con.cursor()
            except Exception:
                continue  # closed: try another connection to this database
            try:
                rows = cur.execute(_HELD_SQL).fetchall()
            except Exception:
                continue
            finally:
                cur.close()
            total += int(rows[0][0]) if rows else 0
            break
    return total


def finish_pending(con: duckdb.DuckDBPyConnection) -> None:
    """Finish the connection's unfinished ``execute()`` result, if any."""
    con.complete()


@contextmanager
def registered(con: duckdb.DuckDBPyConnection, name: str, frame: object) -> Iterator[None]:
    """Expose ``frame`` (a DataFrame or Arrow table) to SQL as the view
    ``name`` for the block, and unregister it even if the block raises."""
    finish_pending(con)
    con.register(name, frame)
    try:
        yield
    finally:
        finish_pending(con)
        con.unregister(name)


def append_frame(con: duckdb.DuckDBPyConnection, table: str, frame: pd.DataFrame) -> None:
    """Append ``frame`` to ``table`` through DuckDB's appender."""
    finish_pending(con)
    con.append(table, frame)
