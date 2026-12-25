"""P49: the health answers list each degraded block and stay 200 with a
``degraded`` flag, never failing because a block is slow or down."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

import stonks.store.state as state_mod
from stonks.store.state import SqliteState
from tests.integration.app.conftest import AUTH


@pytest.fixture(autouse=True)
def _runner_speed_never_counts(monkeypatch):
    """A busy test machine can stall any query for a second. Only the slow
    queries a test records itself count here."""
    monkeypatch.setattr(state_mod, "SLOW_QUERY_SECONDS", 1e9)


def _stall_a_lab_job(app) -> str:
    services = app.state.services
    # The start resumes every queued job in the background. Let it finish
    # first, or it can pick up this job and run it before the claim below.
    assert services.drain.wait_resumed(30)
    store = services.runner.store
    job = store.create("lab_run", {})
    store.claim(job.id)
    old = (datetime.now(UTC) - timedelta(hours=2)).isoformat(timespec="microseconds")
    with SqliteState(services.context.settings.state.path) as s:
        s.execute("UPDATE jobs SET progress_at=? WHERE id=?", [old, job.id])
    return job.id


def test_nothing_degraded(client):
    state_mod.SLOW_QUERIES.clear()
    body = client.get("/api/health/report").json()
    assert body["degraded"] is False and body["degraded_blocks"] == []
    assert client.get("/api/health").json()["degraded"] is False


def test_the_report_lists_degraded_blocks_and_stays_200(app, client, remote):
    state_mod.SLOW_QUERIES.clear()
    job_id = _stall_a_lab_job(app)
    state_mod.SLOW_QUERIES.record("SELECT * FROM backfill_units", 76.2, "status-1")
    try:
        resp = client.get("/api/health/report")
        assert resp.status_code == 200
        body = resp.json()
        assert body["degraded"] is True
        blocks = {b["block"]: b for b in body["degraded_blocks"]}
        assert set(blocks) == {"state_queries", "lab_job"}
        assert blocks["lab_job"]["subject"] == job_id
        assert blocks["lab_job"]["message"].startswith(f"The lab run job {job_id} has made no")
        assert "the slowest took 76.2 s" in blocks["state_queries"]["message"]

        # The public probe says degraded from the last results, with no detail.
        live = remote.get("/api/health")
        assert live.status_code == 200
        assert live.json()["status"] == "ok" and live.json()["degraded"] is True
        assert "degraded_blocks" not in live.json()
        assert remote.get("/api/health/report", headers=AUTH).json()["degraded"] is True
    finally:
        state_mod.SLOW_QUERIES.clear()
