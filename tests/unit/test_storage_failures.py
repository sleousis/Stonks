"""Storage failures read as plain sentences (REQ-OPS-XC-13, REQ-QUAL-RES-10)."""

from __future__ import annotations

import errno
import sqlite3
from pathlib import Path

import duckdb
import pytest

from stonks.store.failures import (
    DATABASE_LOST,
    DISK_FULL,
    LAKE_LOCKED,
    STATE_LOCKED,
    lake_lost,
    storage_failure,
)
from stonks.store.lake import LakeLocked


@pytest.mark.parametrize(
    ("exc", "sentence"),
    [
        (OSError(errno.ENOSPC, "No space left on device"), DISK_FULL),
        (sqlite3.OperationalError("database or disk is full"), DISK_FULL),
        (duckdb.IOException("IO Error: Could not write: No space left on device"), DISK_FULL),
        (duckdb.IOException("IO Error: There is not enough space on the disk."), DISK_FULL),
        (LakeLocked(Path("lake.duckdb")), LAKE_LOCKED),
        (
            duckdb.IOException("IO Error: Could not set lock on file: Conflicting lock is held"),
            LAKE_LOCKED,
        ),
        (
            duckdb.IOException(
                'IO Error: Cannot open file "lake.duckdb": The process cannot access the file '
                "because it is being used by another process."
            ),
            LAKE_LOCKED,
        ),
        (sqlite3.OperationalError("database is locked"), STATE_LOCKED),
        (sqlite3.OperationalError("disk I/O error"), DATABASE_LOST),
        (duckdb.ConnectionException("Connection Error: Connection already closed!"), DATABASE_LOST),
    ],
    ids=lambda v: type(v).__name__ if isinstance(v, BaseException) else "",
)
def test_each_storage_failure_has_its_sentence(exc, sentence):
    assert storage_failure(exc) == sentence


@pytest.mark.parametrize(
    "exc",
    [
        ValueError("the vendor said: disk is full"),
        sqlite3.OperationalError("no such table: fills"),
        duckdb.CatalogException("Catalog Error: Table bars does not exist"),
        PermissionError(errno.EACCES, "denied"),
    ],
)
def test_other_errors_are_not_storage_failures(exc):
    assert storage_failure(exc) is None


def test_the_cause_is_found_behind_a_wrapping_error():
    outer = RuntimeError("could not store the result")
    outer.__cause__ = sqlite3.OperationalError("database or disk is full")
    assert storage_failure(outer) == DISK_FULL


def test_a_lost_lake_is_told_from_an_error_the_next_statement_survives():
    lost = duckdb.FatalException("FATAL Error: Failed to create checkpoint")
    wrapped = RuntimeError("could not store the bars")
    wrapped.__cause__ = lost
    assert lake_lost(lost) and lake_lost(wrapped)
    assert lake_lost(duckdb.InternalException("database has been invalidated because of ..."))
    assert not lake_lost(duckdb.CatalogException("Catalog Error: Table bars does not exist"))
    assert not lake_lost(duckdb.IOException("IO Error: No space left on device"))
    assert not lake_lost(RuntimeError("the vendor said: database has been invalidated"))


def test_the_sentences_say_what_to_do_and_name_no_file():
    for text in (DISK_FULL, LAKE_LOCKED, STATE_LOCKED, DATABASE_LOST):
        assert text.endswith(".") and "again" in text
        assert "duckdb" not in text.lower() and "sqlite" not in text.lower()
