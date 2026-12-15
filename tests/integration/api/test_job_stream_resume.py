"""A job stream picks up where a dropped one stopped (REQ-API-JOBS-5).

A client that reconnects with ``Last-Event-ID`` gets ids that carry on
after the last one it saw, and its first event is always the job's current
state, so the final state is never missed.
"""

from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from tests.integration.app.conftest import AUTH


def _events(client: TestClient, url: str, **kw) -> list[tuple[str, str, dict]]:
    """``(event, id, data)`` for each event of the stream."""
    found: list[tuple[str, str, dict]] = []
    name, ident, data = "message", "", None
    with client.stream("GET", url, **kw) as resp:
        assert resp.status_code == 200, resp.read()
        for line in [*resp.iter_lines(), ""]:
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("id:"):
                ident = line[len("id:") :].strip()
            elif line.startswith("data:"):
                data = json.loads(line[len("data:") :])
            elif not line.strip() and data is not None:
                # A blank line ends an event, whatever order its fields came in.
                found.append((name, ident, data))
                name, ident, data = "message", "", None
    return found


def _finished_job(app, client: TestClient) -> str:
    runner = app.state.services.runner
    runner.register("quick", lambda params, ctx: {"ok": True})
    job = runner.submit("quick", {})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if client.get(f"/api/jobs/{job.id}", headers=AUTH).json()["status"] == "succeeded":
            return job.id
        time.sleep(0.02)
    raise AssertionError("the job did not finish")


def test_a_reconnect_after_the_last_event_still_gets_the_final_state(app, client):
    job_id = _finished_job(app, client)
    events = _events(client, f"/api/jobs/{job_id}/events", headers={"Last-Event-ID": "7"})
    assert [(name, ident) for name, ident, _ in events] == [("done", "8")]
    assert events[0][2]["status"] == "succeeded"


def test_ids_carry_on_after_the_last_seen_id(app, client):
    orphan = app.state.services.runner.store.create("backtest", {})
    events = _events(client, f"/api/jobs/{orphan.id}/events", headers={"Last-Event-ID": "3"})
    ids = [int(ident) for _, ident, _ in events]
    assert ids[0] == 4
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    assert events[-1][0] == "end"


def test_a_stream_without_a_usable_last_id_starts_at_one(app, client):
    job_id = _finished_job(app, client)
    for header in ({}, {"Last-Event-ID": "abc"}, {"Last-Event-ID": "-5"}):
        events = _events(client, f"/api/jobs/{job_id}/events", headers=header)
        assert [(name, ident) for name, ident, _ in events] == [("done", "1")], header
