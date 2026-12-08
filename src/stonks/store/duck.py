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

Memory caps. DuckDB's own default lets one database take 80 percent of
RAM. Every connection Stonks opens goes through :func:`apply_limits`
(the lake) or :func:`connect_memory` (scratch in-memory databases), which
set ``memory_limit`` (``[lake] duckdb_memory_limit``, else
:data:`DEFAULT_MEMORY_FRACTION` of RAM) and, when configured, ``threads``.
The app sets the values once at start (:func:`configure_limits`).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import duckdb
import pandas as pd

from stonks.memory import total_ram_bytes

#: Share of RAM one DuckDB database may use when no limit is configured.
DEFAULT_MEMORY_FRACTION = 0.25
_SIZE = re.compile(r"^\s*\d+(\.\d+)?\s*(B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)\s*$", re.IGNORECASE)
_limits_lock = threading.Lock()
_memory_limit: str = ""
_threads: int = 0


def configure_limits(memory_limit: str = "", threads: int = 0) -> None:
    """Set the ``memory_limit`` (a size like ``"4GB"``; empty: a share of
    RAM) and ``threads`` (0: DuckDB's default) of every later connection."""
    global _memory_limit, _threads
    text = memory_limit.strip()
    if text and not _SIZE.match(text):
        raise ValueError(f"duckdb memory limit {memory_limit!r} is not a size like 4GB")
    if threads < 0:
        raise ValueError(f"duckdb threads must be 0 or more, got {threads}")
    with _limits_lock:
        _memory_limit, _threads = text, int(threads)


def memory_limit() -> str | None:
    """The ``memory_limit`` new connections get, or ``None`` when neither a
    setting nor the machine's RAM is known (DuckDB's default then)."""
    if _memory_limit:
        return _memory_limit
    total = total_ram_bytes()
    if not total:
        return None
    return f"{int(total * DEFAULT_MEMORY_FRACTION) // 2**20}MiB"


def apply_limits(con: duckdb.DuckDBPyConnection) -> None:
    """Set the configured memory limit and threads on ``con``. Both are
    per database, so this caps every connection to the same file."""
    limit = memory_limit()
    if limit:
        con.execute(f"SET memory_limit = '{limit}'")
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
