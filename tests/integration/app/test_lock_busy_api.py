"""A held database lock answers 503 with Retry-After, never a 500 or a raw
lock error (REQ-QUAL-LIFT-4, REQ-API-WRITE-10, REQ-BOOKS-FAIL-1,
REQ-QUAL-RES-4). Writes wait on the ``lake_write`` lane for a set time and
then get the same plain answer."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

import stonks.api.errors as api_errors
import stonks.app.jobs as jobs_mod
from stonks.app.errors import BusyError
from stonks.app.journal import JournalService
from stonks.app.universes import LAKE_WRITE_LANE
from stonks.store.lake import LakeLocked
from stonks.store.state import StateLockTimeout
from tests.integration.app.conftest import API_TOKEN, LOOPBACK

AUTH = {"Authorization": f"Bearer {API_TOKEN}"}


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kw: Any) -> None:
        self.events.append((event, kw))

    def error(self, event: str, **kw: Any) -> None:
        self.events.append((event, kw))


LOCK_ERRORS = [
    LakeLocked(Path("lake.duckdb")),
    duckdb.IOException(
        'IO Error: Could not set lock on file "lake.duckdb": Conflicting lock is held'
    ),
    sqlite3.OperationalError("database is locked"),
    StateLockTimeout("database is locked", statement="SELECT * FROM fills WHERE id = ?"),
]


def _assert_busy(resp, code: str) -> None:
    assert resp.status_code == 503, resp.text
    assert int(resp.headers["Retry-After"]) > 0
    body = resp.json()
    assert body["code"] == code
    assert "retry" in body["detail"].lower()
    assert "conflicting" not in resp.text.lower()  # no raw lock error
    assert "lake.duckdb" not in resp.text  # no file path


@pytest.mark.parametrize("exc", LOCK_ERRORS, ids=lambda e: type(e).__name__)
def test_a_books_read_under_a_held_lock_is_busy_not_500(client, monkeypatch, exc):
    def locked(self, *args, **kwargs):
        raise exc

    monkeypatch.setattr(JournalService, "trades", locked)
    code = "state_busy" if isinstance(exc, sqlite3.Error) else "lake_busy"
    _assert_busy(client.get("/api/journal/trades", headers=AUTH), code)


def test_the_lock_wait_is_logged_with_its_statement(client, monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(api_errors, "_log", rec)

    def locked(self, *args, **kwargs):
        raise StateLockTimeout("database is locked", statement="SELECT * FROM fills WHERE id = ?")

    monkeypatch.setattr(JournalService, "trades", locked)
    _assert_busy(client.get("/api/journal/trades", headers=AUTH), "state_busy")
    [event] = [kw for ev, kw in rec.events if ev == "api.lock_busy"]
    assert event["path"] == "/api/journal/trades"
    assert event["statement"] == "SELECT * FROM fills WHERE id = ?"


def test_other_database_errors_stay_500(client, monkeypatch):
    def broken(self, *args, **kwargs):
        raise sqlite3.OperationalError("no such table: fills")

    monkeypatch.setattr(JournalService, "trades", broken)
    quiet = TestClient(client.app, client=LOOPBACK, raise_server_exceptions=False)
    resp = quiet.get("/api/journal/trades", headers=AUTH)
    assert resp.status_code == 500
    assert resp.json()["code"] == "internal_error"


def test_a_lake_write_behind_a_busy_lane_answers_503_after_a_set_wait(client, monkeypatch):
    monkeypatch.setattr(jobs_mod, "LANE_WAIT_SECONDS", 0.3)
    runner = client.app.state.services.runner
    busy, free = threading.Event(), threading.Event()

    def long_write() -> None:
        busy.set()
        assert free.wait(60)

    holder = threading.Thread(
        target=lambda: runner.run_in_lane(LAKE_WRITE_LANE, long_write, timeout=60)
    )
    holder.start()
    try:
        assert busy.wait(60)
        body = {"id": "mine", "kind": "list", "name": "Mine", "spec": {"tickers": ["UP.US"]}}
        _assert_busy(client.post("/api/universes", json=body, headers=AUTH), "lake_busy")
    finally:
        free.set()
        holder.join(60)
    # the refused write was dropped, never run later: a retry now succeeds
    body = {"id": "mine", "kind": "list", "name": "Mine", "spec": {"tickers": ["UP.US"]}}
    assert client.post("/api/universes", json=body, headers=AUTH).status_code == 201


def test_a_busy_lane_is_a_busy_error(services, monkeypatch):
    monkeypatch.setattr(jobs_mod, "LANE_WAIT_SECONDS", 0.2)
    free = threading.Event()
    busy = threading.Event()

    def long_write() -> None:
        busy.set()
        assert free.wait(60)

    holder = threading.Thread(
        target=lambda: services.runner.run_in_lane(LAKE_WRITE_LANE, long_write, timeout=60)
    )
    holder.start()
    try:
        assert busy.wait(60)
        with pytest.raises(BusyError) as caught:
            services.runner.run_in_lane(LAKE_WRITE_LANE, lambda: None)
    finally:
        free.set()
        holder.join(60)
    assert caught.value.retry_after > 0
    assert caught.value.headers["Retry-After"] == str(caught.value.retry_after)
