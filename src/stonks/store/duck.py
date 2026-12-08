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
``threads`` is set only when configured.

One owner per process. ``memory_limit`` belongs to a DuckDB database, and a
process shares one database per lake file across its connections, so the
value is process wide: the app sets it from ``[lake]`` at start
(:func:`configure_limits`), and the CLI backfill, which owns its process,
sets its own ``[ingest.backfill]`` values the same way. The in-app
backfill sets nothing, so it never fights the app's lake value.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

import duckdb
import pandas as pd

from stonks.memory import is_size, size_bytes, total_ram_bytes

#: Without a setting, DuckDB may use at least this share of RAM (its own
#: default, 80 percent, wins when larger).
DEFAULT_MEMORY_FRACTION = 0.5
_limits_lock = threading.Lock()
_memory_limit: str = ""
_threads: int = 0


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


def apply_limits(con: duckdb.DuckDBPyConnection) -> None:
    """Set the configured memory limit and threads on ``con``. Both are
    per database, so this caps every connection to the same file. With no
    limit configured, the connection keeps DuckDB's value unless half of
    RAM is larger."""
    limit = _memory_limit
    if limit:
        con.execute(f"SET memory_limit = '{limit}'")
    else:
        floor = _floor_bytes()
        # fetchall reads the result to its end (the one-result rule above)
        rows = con.execute("SELECT current_setting('memory_limit')").fetchall()
        current = size_bytes(str(rows[0][0])) if rows else None
        if floor and current is not None and floor > current:
            con.execute(f"SET memory_limit = '{floor // 2**20}MiB'")
    if _threads:
        con.execute(f"SET threads = {_threads}")


def connect_memory() -> duckdb.DuckDBPyConnection:
    """A scratch in-memory DuckDB database with the memory caps applied
    (use instead of a bare ``duckdb.connect()``)."""
    con = duckdb.connect()
    try:
        apply_limits(con)
    except BaseException:
        con.close()
        raise
    return con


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
