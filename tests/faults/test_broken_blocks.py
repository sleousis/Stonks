"""One broken block never stops the API, the tick or the kill switch, and the
health page names it (REQ-QUAL-RES-8)."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from stonks.app.backfill_job import BackfillJobService
from stonks.app.ticks import TickRequest
from stonks.store.state import SqliteState
from tests.integration.app.conftest import AUTH

WAIT = 60.0


@contextmanager
def _backfill(client, faults, monkeypatch) -> Iterator[None]:
    """The run thread meets a full disk."""
    backfill = client.app.state.services.backfill

    def full(*_args: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(BackfillJobService, "_run", full)
    monkeypatch.setattr("stonks.app.backfill_job.check_start", lambda *_a: [])
    monkeypatch.setattr(backfill._progress, "begin", lambda *_a, **_k: None)
    from stonks.app.backfill_job import BackfillStartRequest

    backfill._start(BackfillStartRequest())
    assert backfill.wait(WAIT)
    yield


@contextmanager
def _lab(client, faults, monkeypatch) -> Iterator[None]:
    """Every lab job crashes."""
    runner = client.app.state.services.runner

    def crash(_params: Any, _ctx: Any) -> None:
        raise RuntimeError("the lab is broken")

    runner.register("lab_run", crash)
    for _ in range(3):
        assert runner.wait(runner.submit("lab_run", {}).id, timeout=WAIT).status == "failed"
    yield


@contextmanager
def _notify(client, faults, monkeypatch) -> Iterator[None]:
    """Telegram refuses every message."""
    now = datetime.now(UTC).isoformat()
    with SqliteState(client.app.state.services.context.settings.state.path) as state:
        owner = state.sql("SELECT id FROM users ORDER BY created_at LIMIT 1")[0]["id"]
        state.execute("PRAGMA foreign_keys = OFF")
        for n in range(3):
            state.execute(
                "INSERT INTO notification_deliveries (notification_id, user_id, channel, target_id,"
                " status, next_attempt_at, created_at, updated_at)"
                " VALUES (?, ?, 'telegram', 'chat', 'dead', ?, ?, ?)",
                [9000 + n, owner, now, now, now],
            )
    yield


@contextmanager
def _assistant(client, faults, monkeypatch) -> Iterator[None]:
    """The model server is gone."""
    context = client.app.state.services.context
    context.base_settings.assistant.enabled = True
    context.base_settings.assistant.base_url = faults.dead_model()
    context.invalidate_settings()
    yield


@contextmanager
def _streaming(client, faults, monkeypatch) -> Iterator[None]:
    """The stream engine died without saying so."""
    from stonks.engine.status import EngineStatusStore

    context = client.app.state.services.context
    context.base_settings.streaming.enabled = True
    context.invalidate_settings()
    EngineStatusStore(context.settings.state.path).start(
        "eng-1", calendar="XNYS", now=datetime.now(UTC) - timedelta(hours=1)
    )
    yield


BLOCKS: dict[str, tuple[Callable[..., Any], str]] = {
    "backfill": (_backfill, "The disk is full"),
    "lab": (_lab, "lab jobs crashed"),
    "notifications": (_notify, "Telegram messages"),
    "assistant_model": (_assistant, "The assistant model is offline"),
    "streaming": (_streaming, "The live engine has not reported"),
}


@pytest.mark.parametrize("block", sorted(BLOCKS))
def test_a_broken_block_is_named_and_stops_nothing_else(client, faults, monkeypatch, block):
    break_it, sentence = BLOCKS[block]
    services = client.app.state.services
    before = client.get("/api/health/report", headers=AUTH).json()["degraded_blocks"]
    assert block not in {b["block"] for b in before}

    with break_it(client, faults, monkeypatch):
        report = client.get("/api/health/report", headers=AUTH)
        assert report.status_code == 200
        named = {b["block"]: b["message"] for b in report.json()["degraded_blocks"]}
        assert sentence in named.get(block, ""), named
        live = client.get("/api/health")
        assert live.status_code == 200 and live.json()["degraded"] is True

        tick = services.ticks.run(TickRequest(tickers=["UP.US"], as_of=date(2026, 3, 23)))
        assert tick.status == "ok"

        started = time.monotonic()
        kill = client.post(
            "/api/halts/kill", json={"scope": "global", "reason": "drill"}, headers=AUTH
        )
        assert kill.status_code == 201, kill.text
        assert time.monotonic() - started < 2.0


def test_a_slow_state_db_is_named(client):
    """A query past the slow limit shows on the health page, and the page
    itself still answers."""
    import stonks.store.state as state_mod

    state_mod.SLOW_QUERIES.clear()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(state_mod, "SLOW_QUERY_SECONDS", 0.0)
        assert client.get("/api/strategies", headers=AUTH).status_code == 200
    try:
        blocks = client.get("/api/health/report", headers=AUTH).json()["degraded_blocks"]
    finally:
        state_mod.SLOW_QUERIES.clear()
    assert "state_queries" in {b["block"] for b in blocks}


def test_the_public_probe_answers_while_the_state_db_is_slow(client, faults):
    """The liveness probe never waits on the state DB."""
    client.get("/api/health/report", headers=AUTH)
    with faults.slow_state():
        started = time.monotonic()
        response = client.get("/api/health")
        assert response.status_code == 200
        assert time.monotonic() - started < 3.0
