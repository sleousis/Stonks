"""Tell a held database lock apart from every other database error.

DuckDB allows one writing process per lake file, and SQLite one writer at
a time. A request that meets a held lock is not broken: it should be told
to retry in a moment (HTTP 503 with ``Retry-After``), never get a raw lock
error or a 500 (REQ-QUAL-LIFT-4, REQ-QUAL-RES-4). The API's error handlers
use these helpers, so every route gets the same answer.
"""

from __future__ import annotations

import sqlite3

import duckdb

from stonks.store.lake import LakeLocked, is_lock_conflict

#: SQLite's messages for a lock it waited for and did not get.
_SQLITE_LOCKED = ("database is locked", "database table is locked")

#: The error types a held lock can raise; the API installs one handler on
#: each and lets :func:`is_lock_busy` tell a lock from other failures.
LOCK_ERROR_TYPES: tuple[type[Exception], ...] = (
    LakeLocked,
    duckdb.IOException,
    sqlite3.OperationalError,
)


def is_lock_busy(exc: BaseException) -> bool:
    """True when ``exc`` means another writer holds the lake or the state
    database: a later retry can succeed."""
    if isinstance(exc, LakeLocked):
        return True
    if isinstance(exc, duckdb.IOException):
        return is_lock_conflict(exc)
    return is_state_lock(exc)


def is_state_lock(exc: BaseException) -> bool:
    """True when ``exc`` means another connection holds the state
    database's write lock."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    text = str(exc).lower()
    return any(phrase in text for phrase in _SQLITE_LOCKED)


def lock_statement(exc: BaseException) -> str | None:
    """The statement that waited for the lock, when the error knows it
    (``StateLockTimeout``). Never the parameters."""
    statement = getattr(exc, "statement", None)
    return statement if isinstance(statement, str) else None
