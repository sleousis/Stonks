"""Start, stop and read the intraday engine from the API (REQ-ADV-PROC-7)
and its history (REQ-ADV-IMON-12). Admins only, a reason every time,
written to the engine history and the audit log. The launcher is a fake:
nothing is spawned."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.accounts import PortfolioRepository, Scope
from stonks.engine.control import EngineControl, LaunchResult
from stonks.engine.settings import EngineBookSettings, control_dir_for
from stonks.store.state import SqliteState


class FakeLauncher:
    def __init__(self) -> None:
        self.calls: list[tuple[EngineControl, date]] = []

    def launch(self, control: EngineControl, session: date) -> LaunchResult:
        self.calls.append((control, session))
        return LaunchResult(pid=4242, command=("fake",))


@pytest.fixture
def launcher(monkeypatch) -> FakeLauncher:
    import stonks.engine.process as process_mod
    import stonks.scheduling.jobs as jobs_mod

    fake = FakeLauncher()
    monkeypatch.setattr(jobs_mod, "engine_launcher", lambda: fake)
    # every day is a session here, so the test runs on any weekday
    now = datetime.now(UTC)
    monkeypatch.setattr(process_mod, "session_window", lambda _cal, _day: (now, now))
    return fake


@pytest.fixture
def engine_on(settings, people):
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=people["alice"]["id"], role=people["alice"]["role"])
        pf = PortfolioRepository(state).create(scope, name="Alice intraday").id
    settings.engine.enabled = True
    settings.engine.books = [EngineBookSettings(id="bars", portfolio_id=pf, strategies=["x"])]
    return EngineControl(control_dir_for(settings.engine, settings.state.path))


def _history(client, who) -> list[dict]:
    got = client.get("/api/stream/engine/history", headers=who["headers"])
    assert got.status_code == 200, got.text
    return got.json()["items"]


def test_an_admin_starts_the_engine_with_a_reason(engine_on, launcher, client, people, settings):
    ada = people["ada"]
    status = client.get("/api/stream/engine", headers=ada["headers"]).json()
    assert (status["enabled"], status["running"], status["books"]) == (True, False, 1)
    started = client.post(
        "/api/stream/engine/start", json={"reason": "late open after a fix"}, headers=ada["headers"]
    )
    assert started.status_code == 200, started.text
    assert len(launcher.calls) == 1
    # the process reads who asked and why from the control folder
    request = engine_on.take_start_request()
    assert request is not None and request.reason == "late open after a fix"
    assert ada["id"] in request.actor
    [row] = _history(client, ada)
    assert (row["kind"], row["reason"]) == ("start_request", "late open after a fix")
    assert ada["id"] in row["actor"]
    with SqliteState(settings.state.path) as state:
        audit = state.sql("SELECT action, details_json FROM audit_log WHERE action LIKE 'engine.%'")
    assert [r["action"] for r in audit] == ["engine.start"]


def test_a_start_needs_a_reason_and_refuses_a_running_engine(engine_on, launcher, client, people):
    ada = people["ada"]["headers"]
    short = client.post("/api/stream/engine/start", json={"reason": ""}, headers=ada)
    assert short.status_code == 422
    lock = engine_on.acquire()
    try:
        again = client.post("/api/stream/engine/start", json={"reason": "twice"}, headers=ada)
        assert again.status_code == 409
    finally:
        lock.release()
    assert launcher.calls == []


def test_a_start_is_refused_while_the_engine_is_off(launcher, client, people, settings):
    settings.engine.enabled = False
    off = client.post(
        "/api/stream/engine/start", json={"reason": "try"}, headers=people["ada"]["headers"]
    )
    assert off.status_code == 409
    assert "intraday trading is off" in off.text
    assert launcher.calls == []


def test_a_start_is_refused_while_live_prices_are_off(
    engine_on, launcher, client, people, settings
):
    settings.streaming.enabled = False
    off = client.post(
        "/api/stream/engine/start", json={"reason": "try"}, headers=people["ada"]["headers"]
    )
    assert off.status_code == 409 and "real-time prices are off" in off.text
    assert launcher.calls == []


def test_a_start_is_refused_after_the_crash_limit(engine_on, launcher, client, people, settings):
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with SqliteState(settings.state.path) as state:
        for i in range(3):
            state.execute(
                "INSERT INTO engine_runs (id, session_date, mode, status, started_at)"
                " VALUES (?, ?, 'live', 'crashed', ?)",
                [f"eng_{i}", now[:10], now],
            )
    status = client.get("/api/stream/engine", headers=people["ada"]["headers"]).json()
    assert status["crash_limit_reached"] is True and status["recent_crashes"] == 3
    refused = client.post(
        "/api/stream/engine/start", json={"reason": "again"}, headers=people["ada"]["headers"]
    )
    assert refused.status_code == 409
    assert "crashed 3 times" in refused.text
    assert launcher.calls == []


def test_an_admin_stops_the_running_engine(engine_on, client, people):
    ada = people["ada"]
    idle = client.post("/api/stream/engine/stop", json={"reason": "x" * 3}, headers=ada["headers"])
    assert idle.status_code == 409
    lock = engine_on.acquire()
    try:
        stopped = client.post(
            "/api/stream/engine/stop", json={"reason": "broker outage"}, headers=ada["headers"]
        )
        assert stopped.status_code == 200, stopped.text
        request = engine_on.stop_request()
        assert request is not None and request.reason == "broker outage"
        assert ada["id"] in request.actor
    finally:
        lock.release()
    [row] = _history(client, ada)
    assert (row["kind"], row["reason"]) == ("stop_request", "broker outage")


@pytest.mark.parametrize("who", ["alice", "vic"])
def test_only_an_admin_controls_or_reads_the_engine(engine_on, launcher, client, people, who):
    headers = people[who]["headers"]
    assert client.get("/api/stream/engine", headers=headers).status_code == 403
    assert client.get("/api/stream/engine/history", headers=headers).status_code == 403
    for action in ("start", "stop"):
        got = client.post(f"/api/stream/engine/{action}", json={"reason": "mine"}, headers=headers)
        assert got.status_code == 403
    assert launcher.calls == []


def test_stopping_a_book_is_in_the_engine_history(engine_on, client, people):
    stop = client.post(
        "/api/stream/engine-books/bars/stop",
        json={"reason": "odd fills"},
        headers=people["alice"]["headers"],
    )
    assert stop.status_code == 200, stop.text
    [row] = _history(client, people["ada"])
    assert (row["kind"], row["book_id"], row["reason"]) == ("halt", "bars", "odd fills")
    assert people["alice"]["id"] in row["actor"]
