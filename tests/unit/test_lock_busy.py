"""A database lock never surfaces as a raw error (REQ-QUAL-LIFT-4,
REQ-QUAL-RES-4): lock errors are told apart from other database errors,
and a state lock wait is bounded and logs the statement that waited."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

import duckdb
import pytest

import stonks.store.state as state_mod
from stonks.store.busy import is_lock_busy, lock_statement
from stonks.store.lake import LakeLocked
from stonks.store.state import SqliteState, StateLockTimeout


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kw: Any) -> None:
        self.events.append((event, kw))


@pytest.mark.parametrize(
    "exc",
    [
        LakeLocked(Path("lake.duckdb")),
        duckdb.IOException(
            'IO Error: Could not set lock on file "lake.duckdb": Conflicting lock is held'
        ),
        sqlite3.OperationalError("database is locked"),
        sqlite3.OperationalError("database table is locked"),
        StateLockTimeout("database is locked", statement="BEGIN IMMEDIATE"),
    ],
)
def test_lock_errors_are_busy(exc):
    assert is_lock_busy(exc)


@pytest.mark.parametrize(
    "exc",
    [
        ValueError("locked out"),
        sqlite3.OperationalError("no such table: fills"),
        duckdb.IOException("IO Error: No such file or directory"),
        RuntimeError("database is locked"),  # not a database error at all
    ],
)
def test_other_errors_are_not_busy(exc):
    assert not is_lock_busy(exc)


def test_the_statement_comes_from_a_state_lock_timeout():
    assert lock_statement(StateLockTimeout("x", statement="SELECT 1")) == "SELECT 1"
    assert lock_statement(sqlite3.OperationalError("database is locked")) is None


def _held(tmp_path, monkeypatch) -> tuple[SqliteState, SqliteState]:
    monkeypatch.setattr(state_mod, "BUSY_TIMEOUT_SECONDS", 0.2)
    path = tmp_path / "s.sqlite"
    holder = SqliteState(path)
    holder.execute("CREATE TABLE t (x INTEGER)")
    waiter = SqliteState(path)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("INSERT INTO t VALUES (1)")
    return holder, waiter


def test_a_state_lock_wait_is_bounded_and_logs_the_statement(tmp_path, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(state_mod, "_log", rec)
    holder, waiter = _held(tmp_path, monkeypatch)
    try:
        started = time.monotonic()
        with pytest.raises(StateLockTimeout) as caught:
            waiter.execute("INSERT INTO t VALUES (?)", [424242])
        assert time.monotonic() - started < 5.0
    finally:
        holder.execute("ROLLBACK")
        holder.close()
        waiter.close()
    assert caught.value.statement == "INSERT INTO t VALUES (?)"
    assert isinstance(caught.value, sqlite3.OperationalError)  # old catches still match
    [event] = [kw for ev, kw in rec.events if ev == "state.lock_timeout"]
    assert event["query"] == "INSERT INTO t VALUES (?)"
    assert event["thread"] == "MainThread"
    assert event["seconds"] >= 0.0
    assert "424242" not in str(event)  # parameters never land in the log


def test_a_transaction_that_cannot_start_names_its_begin(tmp_path, monkeypatch):
    monkeypatch.setattr(state_mod, "_log", _Recorder())
    holder, waiter = _held(tmp_path, monkeypatch)
    try:
        with pytest.raises(StateLockTimeout) as caught, waiter.transaction():
            pass
    finally:
        holder.execute("ROLLBACK")
        holder.close()
        waiter.close()
    assert caught.value.statement == "BEGIN IMMEDIATE"
    assert is_lock_busy(caught.value)


def test_other_state_errors_are_unchanged(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as s, pytest.raises(sqlite3.OperationalError) as caught:
        s.con.execute("SELECT * FROM missing")
    assert not isinstance(caught.value, StateLockTimeout)
