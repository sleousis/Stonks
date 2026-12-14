"""A lake file that does not open starts the app degraded (REQ-DATA-STORE-14):
it serves, says which file and why, and picks the file up when it is fixed."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app import context as context_mod
from stonks.app.context import AppContext
from stonks.app.errors import LakeUnavailableError
from stonks.store.lake import DuckDBLake
from tests.integration.app.conftest import AUTH, LOOPBACK


@pytest.fixture
def damaged(settings):
    settings.lake.path.parent.mkdir(parents=True, exist_ok=True)
    settings.lake.path.write_bytes(b"not a database" * 1000)
    return settings


def test_the_app_serves_and_names_the_file_and_the_reason(damaged):
    with TestClient(
        create_app(damaged), client=LOOPBACK, headers=AUTH, base_url="http://127.0.0.1"
    ) as client:
        live = client.get("/api/health")
        assert live.status_code == 200 and live.json()["degraded"] is True
        ready = client.get("/api/health/ready")
        assert ready.status_code == 503 and "lake" in ready.text

        report = client.get("/api/health/report")
        assert report.status_code == 200, report.text
        body = report.json()
        assert body["healthy"] is False
        check = next(c for c in body["checks"] if c["name"] == "lake_open")
        assert check["ok"] is False
        assert damaged.lake.path.name in check["detail"] and "damaged" in check["detail"]
        assert str(damaged.lake.path.parent) not in report.text
        assert body["degraded_blocks"][0]["block"] == "lake"

        # what needs the lake says so, what does not still answers
        refused = client.get("/api/ingest/runs")
        assert refused.status_code == 503
        assert refused.json()["code"] == "lake_unavailable"
        assert client.get("/api/data/jobs").status_code == 200


def test_the_hosted_scheduler_and_backfill_do_not_stop_the_start(damaged, monkeypatch):
    """Everything the app starts beside the API meets the bad file too."""
    damaged.scheduler.backend = "in_process"
    damaged.ingest.backfill.run_in_app = True
    damaged.ingest.backfill.auto_start = True
    damaged.api.allowed_hosts = ["testserver"]
    app = create_app(damaged)
    with TestClient(app, client=LOOPBACK, headers=AUTH, base_url="http://127.0.0.1") as client:
        assert client.get("/api/health").status_code == 200
        backfill = client.get("/api/ingest/backfill/status")
        assert backfill.status_code == 200, backfill.text
        assert app.state.services.backfill.wait(30)
        ready = client.get("/api/deploy/readiness")
        # no lake migrations listed: the deployer's gate refuses the release
        if ready.status_code == 200:
            assert ready.json()["migrations"]["lake"] == []


def test_the_lake_comes_back_without_a_restart(damaged, monkeypatch):
    monkeypatch.setattr(context_mod, "LAKE_RETRY_SECONDS", 0.0)
    context = AppContext(damaged)
    context.start()
    try:
        with pytest.raises(LakeUnavailableError, match="damaged"), context.lake():
            pass
        damaged.lake.path.unlink()
        with context.lake() as lake:
            assert lake.applied_migration_names()  # migrated on the way back
        assert context.lake_problem is None
    finally:
        context.close()


def test_a_file_that_stays_bad_is_not_tried_on_every_request(damaged, monkeypatch):
    context = AppContext(damaged)
    context.start()
    tries: list[object] = []

    def opened(path):
        tries.append(path)
        return DuckDBLake(path)

    monkeypatch.setattr(context_mod, "DuckDBLake", opened)
    for _ in range(3):
        with pytest.raises(LakeUnavailableError), context.lake():
            pass
    assert tries == []
    context.close()


def test_the_deployers_rehearsal_still_fails_on_it(damaged, monkeypatch):
    """A release that cannot open the lake must not pass its rehearsal: the
    start fails, so every probe answers 503 ``start_failed``."""
    from stonks.autodeploy.contract import REHEARSAL_ENV

    monkeypatch.setenv(REHEARSAL_ENV, "1")
    damaged.api.allowed_hosts = ["testserver"]
    app = create_app(damaged)
    with TestClient(app, client=LOOPBACK) as client:
        assert client.get("/api/health/report").json()["code"] == "start_failed"
        assert client.get("/api/health/live").status_code == 503
    assert app.state.startup.failed


def test_a_migration_that_fails_still_stops_the_start(settings, monkeypatch):
    def refuse(self):
        raise RuntimeError("refusing to drop a table with data")

    monkeypatch.setattr(DuckDBLake, "migrate", refuse)
    with pytest.raises(RuntimeError, match="refusing"):
        AppContext(settings).start()
