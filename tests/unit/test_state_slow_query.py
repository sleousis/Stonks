"""P49: a slow state query (a lock wait or a cold read) is logged with the
query and the thread that waited, so a stall is never silent."""

from __future__ import annotations

import threading
from typing import Any

import stonks.store.state as state_mod
from stonks.store.state import SqliteState


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kw: Any) -> None:
        self.events.append((event, kw))


def test_a_slow_query_is_logged_with_its_thread(tmp_path, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(state_mod, "_log", rec)
    monkeypatch.setattr(state_mod, "SLOW_QUERY_SECONDS", 0.0)
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.sql("SELECT 1")
        s.execute("CREATE TABLE t (x INTEGER)")
    # a background thread an earlier test left in this worker logs here too
    me = threading.current_thread().name
    events = [kw for ev, kw in rec.events if ev == "state.slow_query" and kw["thread"] == me]
    assert len(events) == 2
    assert events[0]["query"] == "SELECT 1"
    assert events[0]["seconds"] >= 0.0


def test_fast_queries_are_not_logged(tmp_path, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(state_mod, "_log", rec)
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.sql("SELECT 1")
    assert rec.events == []


def test_slow_queries_are_kept_for_the_health_report(tmp_path, monkeypatch):
    monkeypatch.setattr(state_mod, "_log", _Recorder())
    monkeypatch.setattr(state_mod, "SLOW_QUERY_SECONDS", 0.0)
    state_mod.SLOW_QUERIES.clear()
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.sql("SELECT 1")
    me = threading.current_thread().name  # see the first test
    recent = [q for q in state_mod.recent_slow_queries(within_seconds=60.0) if q.thread == me]
    assert [q.query for q in recent] == ["SELECT 1"]
    later = state_mod.recent_slow_queries(within_seconds=60.0, now=recent[0].at + 61.0)
    assert [q for q in later if q.thread == me] == []


def test_the_slow_query_log_is_bounded(monkeypatch):
    state_mod.SLOW_QUERIES.clear()
    for i in range(state_mod.SLOW_QUERY_KEEP + 5):
        state_mod.SLOW_QUERIES.record(f"SELECT {i}", 1.5, "t")
    assert len(state_mod.recent_slow_queries(within_seconds=3600.0)) == state_mod.SLOW_QUERY_KEEP
