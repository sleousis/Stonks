"""Request ids, the request log line, per-route metrics and readiness
(REQ-QUAL-OBS-2, REQ-API-OPS-2, REQ-OPS-OBS-6, REQ-API-OPS-8)."""

from __future__ import annotations

import pytest
import structlog
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from stonks.api import create_app, errors, request_log
from stonks.api.deps import PrincipalDep
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.logging import configure_logging, get_logger
from tests.integration.app.test_api import AUTH, LOOPBACK


@pytest.fixture(autouse=True)
def _fresh_logging(monkeypatch):
    """An earlier test in the same worker may have set the level to ERROR (the
    benchmark tools do) or left these loggers cached with other processors.
    ``capture_logs`` would then miss the lines."""
    configure_logging(level="INFO")
    monkeypatch.setattr(request_log, "_log", structlog.get_logger("stonks.api"))
    monkeypatch.setattr(errors, "_log", structlog.get_logger("stonks.api.errors"))


@pytest.fixture
def app(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    return create_app(settings, services=Services.create(ctx))


@pytest.fixture
def client(app):
    with TestClient(app, client=LOOPBACK, raise_server_exceptions=False) as c:
        yield c


def _requests(logs):
    return [row for row in logs if row["event"] == "api.request"]


def test_a_request_logs_its_route_status_time_and_returned_id(client):
    with capture_logs() as logs:
        res = client.get("/api/jobs/job_nope", headers=AUTH)
    assert res.status_code == 404
    [row] = _requests(logs)
    assert row["method"] == "GET"
    assert row["route"] == "/api/jobs/{job_id}"
    assert row["status"] == 404
    assert row["duration_ms"] >= 0
    assert row["request_id"] == res.headers["x-request-id"]
    assert row["user_id"]


def test_ids_differ_and_a_client_cannot_choose_one(client):
    first = client.get("/api/health", headers={"X-Request-Id": "mine"})
    second = client.get("/api/health")
    ids = {first.headers["x-request-id"], second.headers["x-request-id"]}
    assert len(ids) == 2 and "mine" not in ids


def test_an_unhandled_error_still_returns_the_id(app, client):
    @app.get("/api/boom")
    def boom() -> None:
        raise RuntimeError("no")

    # Before the console's catch-all, whatever else is mounted.
    app.router.routes.insert(0, app.router.routes.pop())
    with capture_logs() as logs:
        res = client.get("/api/boom")
    assert res.status_code == 500
    [row] = _requests(logs)
    assert row["status"] == 500
    assert res.headers["x-request-id"] == row["request_id"]
    [error] = [r for r in logs if r["event"] == "api.unhandled_error"]
    assert error["request_id"] == row["request_id"]


def test_lines_written_inside_a_request_carry_its_id(app, client):
    seen = {}

    @app.get("/api/inside")
    def inside() -> None:
        seen.update(structlog.contextvars.get_contextvars())
        get_logger("t").info("inside")

    app.router.routes.insert(0, app.router.routes.pop())
    res = client.get("/api/inside")
    assert seen["request_id"] == res.headers["x-request-id"]


def test_lines_written_after_sign_in_carry_the_callers_own_id(app, client, capsys):
    @app.get("/api/inside")
    def inside(_: PrincipalDep) -> None:
        structlog.get_logger("t").info("inside")

    app.router.routes.insert(0, app.router.routes.pop())
    client.get("/api/inside", headers={**AUTH, "X-Request-Id": "mcp_0123456789ab"})
    [line] = [x for x in capsys.readouterr().out.splitlines() if '"event": "inside"' in x]
    assert '"request_id": "mcp_0123456789ab"' in line


def test_metrics_show_each_route_and_never_a_raw_path(client):
    client.get("/api/jobs/job_secret", headers=AUTH)
    client.get("/api/health")
    client.get("/api/not-a-route-12345")
    text = client.get("/metrics").text
    assert 'route="/api/jobs/{job_id}",status="404"' in text
    assert 'route="/api/health",status="200"' in text
    assert "stonks_http_request_duration_seconds_bucket{" in text
    assert "stonks_http_requests_in_progress" in text
    assert "stonks_http_streams_open 0" in text
    assert 'stonks_lane_waiting{lane="lake_write"} 0' in text
    assert "job_secret" not in text and "not-a-route-12345" not in text


def test_metrics_carry_the_assistant_chat_families(client):
    """CHAT-OBS-4: turns by outcome, speed histograms, queue depth and cuts."""
    text = client.get("/metrics").text
    for family in (
        "stonks_assistant_turns_total",
        "stonks_assistant_ttft_seconds_bucket{",
        "stonks_assistant_tokens_per_second_count",
        "stonks_assistant_turn_model_load_seconds_count",
        'stonks_assistant_truncations_total{kind="answer"} 0',
        "stonks_assistant_queue_depth 0",
    ):
        assert family in text, family


def test_metrics_say_how_long_the_start_took(client):
    text = client.get("/metrics").text
    [line] = [x for x in text.splitlines() if x.startswith("stonks_api_start_seconds ")]
    assert 0 < float(line.split()[1]) < 60


def test_not_ready_until_the_stores_are_migrated_and_open(app, client):
    services = app.state.services
    assert client.get("/api/health/ready").status_code == 200
    services.context.close()  # the lake is no longer held open
    res = client.get("/api/health/ready")
    assert res.status_code == 503
    assert "lake" in res.json()["detail"]


def test_ready_only_after_start(settings, seeded, fake_source):
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    assert not svc.schedule.readiness().ok
    svc.start()
    try:
        assert svc.schedule.readiness().ok
    finally:
        svc.shutdown()


def test_the_spike_watch_runs_with_the_app(app):
    with TestClient(app, client=LOOPBACK):
        watch = app.state.access_watch
        assert watch.running
    assert not watch.running
