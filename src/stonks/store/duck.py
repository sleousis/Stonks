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
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass

import duckdb
import pandas as pd

#: Environment variables that cap a lake's DuckDB (containers set them, so
#: DuckDB stays inside the container's memory limit and spills to disk).
MEMORY_LIMIT_ENV = "STONKS_DUCKDB_MEMORY_LIMIT"
TEMP_DIR_ENV = "STONKS_DUCKDB_TEMP_DIRECTORY"
THREADS_ENV = "STONKS_DUCKDB_THREADS"

_SIZE = re.compile(r"^\d+(\.\d+)?\s*(B|KB|MB|GB|TB|KIB|MIB|GIB|TIB)$", re.IGNORECASE)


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
        if memory is not None and not _SIZE.match(memory):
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


def apply_limits(con: duckdb.DuckDBPyConnection, limits: DuckLimits | None = None) -> None:
    """Apply ``limits`` (default: from the environment) to ``con``'s database."""
    lim = DuckLimits.from_env() if limits is None else limits
    if lim.memory_limit is not None:
        con.execute(f"SET memory_limit = '{lim.memory_limit}'")
    if lim.temp_directory is not None:
        quoted = lim.temp_directory.replace("'", "''")
        con.execute(f"SET temp_directory = '{quoted}'")
    if lim.threads is not None:
        con.execute(f"SET threads = {int(lim.threads)}")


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
