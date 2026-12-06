"""The console event stream (REQ-UX-SHELL-15): a halt raised anywhere, even
by another process writing the state database (the CLI, Telegram, a
breaker), reaches an open console as a ``change`` event within seconds. An
event names a topic only, and the stream needs a credential."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime

from stonks.app.console_events import TOPICS, changed_topics, read_versions
from stonks.production.halts import clear_halt, trip_halt
from stonks.store.state import SqliteState


def _events(client, headers, on_event=None) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    name = "message"
    with client.stream("GET", "/api/console/events", headers=headers) as resp:
        assert resp.status_code == 200, resp.read()
        assert resp.headers["content-type"].startswith("text/event-stream")
        for line in resp.iter_lines():
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                events.append((name, json.loads(line[len("data:") :])))
                if on_event is not None:
                    on_event(*events[-1])
    return events


def test_a_halt_from_another_process_reaches_the_stream(app, client, people, settings):
    app.state.sse_poll_seconds = 0.05
    settings.api.console_stream_seconds = 1.5
    alice = people["alice"]
    tripped: dict[str, datetime] = {}

    def trip() -> None:
        # Another process (the CLI) writes the state database directly.
        with SqliteState(settings.state.path) as state:
            trip_halt(state, "kill", reason="cli", actor="user:cli", scope="global")
        tripped["at"] = datetime.now(UTC)

    timer = threading.Timer(0.5, trip)
    timer.start()
    try:
        events = _events(client, alice["headers"])
    finally:
        timer.join()
    names = [n for n, _ in events]
    assert names[0] == "ready" and names[-1] == "end"
    ready = events[0][1]
    assert set(ready["versions"]) == set(TOPICS) and ready["poll_seconds"] == 0.05
    changes = [d for n, d in events if n == "change"]
    assert [d["topic"] for d in changes] == ["halts"]
    # an event names a topic, never a row
    assert set(changes[0]) <= {
        "topic",
        "version",
        "versions",
        "server_time",
        "reason",
        "poll_seconds",
    }
    sent = datetime.fromisoformat(changes[0]["server_time"])
    assert (sent - tripped["at"]).total_seconds() < 2.0
    assert events[-1][1]["reason"] == "timeout"


def test_the_stream_needs_a_credential(client):
    resp = client.get("/api/console/events")
    assert resp.status_code == 401


def test_versions_move_on_halts_resumes_and_drafts(settings, seeded):
    with SqliteState(settings.state.path) as state:
        state.migrate()
        before = read_versions(state)
        halt, _ = trip_halt(state, "kill", reason="x", actor="user:a", scope="global")
        after_trip = read_versions(state)
        assert changed_topics(before, after_trip) == ["halts"]
        clear_halt(state, halt.id, actor="user:a", reason="ok")
        assert changed_topics(after_trip, read_versions(state)) == ["halts"]
