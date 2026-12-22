"""Performance plan row 2: the state lock holder is named, background
connections sync NORMAL while tick, order and ledger stay FULL, and job
progress is written at most once a second per job."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

import stonks.store.state as state_mod
from stonks.app.context import AppContext
from stonks.app.jobs import PROGRESS_WRITE_SECONDS, JobRunner, JobStore, ProgressWriter
from stonks.config import Settings
from stonks.scheduling.runs import RunStore
from stonks.store.state import SqliteState

FULL, NORMAL = 2, 1


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kw: Any) -> None:
        self.events.append((event, kw))

    def held(self) -> list[dict[str, Any]]:
        me = threading.current_thread().name
        return [kw for ev, kw in self.events if ev == "state.lock_held" and kw["thread"] == me]


def _sync(state: SqliteState) -> int:
    return int(state.con.execute("PRAGMA synchronous").fetchone()[0])


# ---- the lock holder --------------------------------------------------------


def test_a_long_hold_is_logged_with_thread_and_first_statement(tmp_path, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(state_mod, "_log", rec)
    monkeypatch.setattr(state_mod, "LOCK_HOLD_WARN_SECONDS", 0.01)
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.execute("CREATE TABLE t (x INTEGER)")
        with s.transaction():
            s.execute("INSERT INTO t   VALUES\n (1)")
            s.execute("INSERT INTO t VALUES (2)")
            time.sleep(0.03)
    [event] = rec.held()
    assert event["first_statement"] == "INSERT INTO t VALUES (1)"
    assert event["seconds"] >= 0.01
    assert event["outcome"] == "commit"


def test_a_rolled_back_hold_is_logged_too(tmp_path, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(state_mod, "_log", rec)
    monkeypatch.setattr(state_mod, "LOCK_HOLD_WARN_SECONDS", 0.0)
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.execute("CREATE TABLE t (x INTEGER)")
        with pytest.raises(RuntimeError), s.transaction():
            s.sql("SELECT x FROM t")
            raise RuntimeError("boom")
        assert not s.con.in_transaction
    [event] = rec.held()
    assert event["first_statement"] == "SELECT x FROM t"
    assert event["outcome"] == "rollback"


def test_an_empty_hold_names_no_statement(tmp_path, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(state_mod, "_log", rec)
    monkeypatch.setattr(state_mod, "LOCK_HOLD_WARN_SECONDS", 0.0)
    with SqliteState(tmp_path / "s.sqlite") as s, s.transaction():
        pass
    [event] = rec.held()
    assert event["first_statement"] is None  # never the COMMIT itself


def test_a_short_hold_is_not_logged(tmp_path, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(state_mod, "_log", rec)
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.execute("CREATE TABLE t (x INTEGER)")
        with s.transaction():
            s.execute("INSERT INTO t VALUES (1)")
    assert rec.held() == []
    assert state_mod.LOCK_HOLD_WARN_SECONDS == 0.5


def test_statements_outside_a_transaction_are_not_kept(tmp_path, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(state_mod, "_log", rec)
    monkeypatch.setattr(state_mod, "LOCK_HOLD_WARN_SECONDS", 0.0)
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.execute("CREATE TABLE t (x INTEGER)")  # before the hold
        with s.transaction():
            s.execute("INSERT INTO t VALUES (1)")
        s.execute("INSERT INTO t VALUES (2)")  # after it
        with s.transaction(), s.transaction():  # joins the outer one, logged once
            s.execute("DELETE FROM t")
    assert [e["first_statement"] for e in rec.held()] == [
        "INSERT INTO t VALUES (1)",
        "DELETE FROM t",
    ]


# ---- durability -------------------------------------------------------------


def test_connections_sync_full_by_default(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as s:
        assert _sync(s) == FULL


def test_a_background_connection_syncs_normal(tmp_path):
    with SqliteState(tmp_path / "s.sqlite", durability="normal") as s:
        assert _sync(s) == NORMAL


def test_background_writes_relax_then_restore(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.execute("CREATE TABLE t (x INTEGER)")
        with s.background_writes():
            assert _sync(s) == NORMAL
            s.execute("INSERT INTO t VALUES (1)")
        assert _sync(s) == FULL
        with s.transaction(), s.background_writes():  # cannot change inside a tx
            assert _sync(s) == FULL
            s.execute("INSERT INTO t VALUES (2)")
        assert _sync(s) == FULL


def test_job_and_scheduler_rows_use_background_connections(tmp_path):
    path = tmp_path / "s.sqlite"
    with JobStore(path)._state() as s:
        assert _sync(s) == NORMAL
    with RunStore(path)._state() as s:
        assert _sync(s) == NORMAL


def test_app_context_state_stays_full_unless_asked(tmp_path):
    base = Settings()
    settings = base.model_copy(
        update={"state": base.state.model_copy(update={"path": tmp_path / "state.sqlite"})}
    )
    ctx = AppContext(settings)
    with ctx.state() as s:
        assert _sync(s) == FULL  # tick, orders and the ledger
    with ctx.state(durability="normal") as s:
        assert _sync(s) == NORMAL


# ---- progress throttle ------------------------------------------------------


def test_progress_is_written_at_most_once_a_second_by_default(tmp_path):
    store = JobStore(tmp_path / "s.sqlite")
    assert PROGRESS_WRITE_SECONDS == 1.0
    assert ProgressWriter(store).interval == 1.0
    runner = JobRunner(store, max_workers=1)
    try:
        assert runner._writer.interval == 1.0
    finally:
        runner.shutdown()
