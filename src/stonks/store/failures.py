"""A plain sentence for a storage failure: a full disk, a held lock, a lost
database connection (REQ-OPS-XC-13, REQ-QUAL-RES-10).

These errors hit every unit of a job the same way, and their own text
("IO Error: Could not write file ...") tells a trader nothing. The job
runner, the scheduler and the ingest pipeline ask :func:`storage_failure`
first: it returns the sentence to show, or ``None`` when the error is
something else. The raw error still goes to the log and the admin detail.
"""

from __future__ import annotations

import errno
import sqlite3
from collections.abc import Iterator

import duckdb

from stonks.store.lake import LakeLocked, is_lock_conflict

__all__ = [
    "DATABASE_LOST",
    "DISK_FULL",
    "LAKE_LOCKED",
    "STATE_LOCKED",
    "lake_lost",
    "storage_failure",
]

DISK_FULL = (
    "The disk is full, so this stopped and nothing more was saved. "
    "Free some space, then run it again."
)
LAKE_LOCKED = (
    "Another Stonks process is using the market data, so this could not run. "
    "Try again when it has finished."
)
STATE_LOCKED = (
    "The app database was busy for too long, so this stopped. Try again in a few minutes."
)
DATABASE_LOST = (
    "The connection to a database was lost, so this stopped. Try again. "
    "If it happens again, restart Stonks."
)

#: ``ERROR_HANDLE_DISK_FULL`` and ``ERROR_DISK_FULL`` on Windows.
_WINDOWS_DISK_FULL = frozenset({39, 112})
_DISK_FULL_TEXT = (
    "no space left on device",
    "not enough space on the disk",
    "database or disk is full",
    "disk is full",
    "disk full",
    "disk quota exceeded",
)
_STATE_LOCKED_TEXT = ("database is locked", "database table is locked")
_STATE_LOST_TEXT = (
    "disk i/o error",
    "unable to open database file",
    "cannot operate on a closed database",
)
_LAKE_LOST_TEXT = (
    "database has been invalidated",
    "connection already closed",
    "connection has already been closed",
)


def storage_failure(exc: BaseException) -> str | None:
    """The sentence for ``exc`` when it, or an error it was raised from, is
    a storage failure. ``None`` for every other error."""
    for link in _chain(exc):
        found = _classify(link)
        if found is not None:
            return found
    return None


def lake_lost(exc: BaseException) -> bool:
    """Whether ``exc``, or an error it was raised from, means DuckDB gave the
    lake up. Every later statement on the same connection then fails too,
    and the app cannot open the file again until that connection closes: a
    long job must end, not go on to its next unit."""
    return any(_is_lake_lost(link) for link in _chain(exc))


def _is_lake_lost(exc: BaseException) -> bool:
    if isinstance(exc, duckdb.FatalException):
        return True
    return isinstance(exc, duckdb.Error) and any(p in str(exc).lower() for p in _LAKE_LOST_TEXT)


def _chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    link: BaseException | None = exc
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        yield link
        link = link.__cause__ or (None if link.__suppress_context__ else link.__context__)


def _classify(exc: BaseException) -> str | None:
    if isinstance(exc, LakeLocked):
        return LAKE_LOCKED
    if isinstance(exc, OSError):
        full = exc.errno in (errno.ENOSPC, errno.EDQUOT)
        return DISK_FULL if full or getattr(exc, "winerror", None) in _WINDOWS_DISK_FULL else None
    if not isinstance(exc, sqlite3.Error | duckdb.Error):
        return None  # a vendor message may say anything: only our stores count
    text = str(exc).lower()
    if any(phrase in text for phrase in _DISK_FULL_TEXT):
        return DISK_FULL
    if isinstance(exc, sqlite3.Error):
        if any(phrase in text for phrase in _STATE_LOCKED_TEXT):
            return STATE_LOCKED
        return DATABASE_LOST if any(p in text for p in _STATE_LOST_TEXT) else None
    if isinstance(exc, duckdb.IOException) and is_lock_conflict(exc):
        return LAKE_LOCKED
    return DATABASE_LOST if _is_lake_lost(exc) else None
