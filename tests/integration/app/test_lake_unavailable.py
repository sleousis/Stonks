"""A lake file that does not open starts the app degraded (REQ-DATA-STORE-14):
it serves, says which file and why, and picks the file up when it is fixed."""

from __future__ import annotations

import duckdb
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


def _lose_the_lake(context: AppContext) -> None:
    """A checkpoint that cannot be written, as on a full disk: DuckDB gives
    up the database every connection of this process shares. ``FORCE`` waits
    for a short write of the app's own services to end."""
    with context.lake() as lake:
        lake.con.execute("CREATE OR REPLACE TABLE scratch AS SELECT * FROM range(1000)")
        lake.con.execute("PRAGMA debug_checkpoint_abort='before_header'")
        lake.con.execute("FORCE CHECKPOINT")


@pytest.fixture
def running(settings):
    context = AppContext(settings)
    context.start()
    yield context
    context.close()


def test_a_database_lost_while_running_opens_again_by_itself(running):
    with running.lake() as lake:
        lake.con.execute("CREATE TABLE kept AS SELECT 7 AS n")
    with pytest.raises(duckdb.FatalException):
        _lose_the_lake(running)
    # nothing else holds the broken database, so the next use opens a new one
    with running.lake() as lake:
        assert lake.con.execute("SELECT n FROM kept").fetchall() == [(7,)]
    assert running.lake_problem is None and running.started


def test_a_lost_database_shows_until_it_is_open_again(running, monkeypatch):
    """A connection still open on the broken database keeps DuckDB from
    opening a new one. Until it closes the app says so, and the health
    probes with it."""
    with running.lake() as busy:
        with pytest.raises(duckdb.FatalException):
            _lose_the_lake(running)
        problem = running.lake_problem
        assert problem is not None and "opens it again by itself" in problem
        assert not running.started
        with pytest.raises(LakeUnavailableError, match="storage error"), running.lake():
            pass
        assert busy.con is not None
    monkeypatch.setattr(context_mod, "LAKE_RETRY_SECONDS", 0.0)
    with running.lake() as lake:
        assert lake.con.execute("SELECT 1").fetchall() == [(1,)]
    assert running.lake_problem is None and running.started


def test_a_loss_the_caller_kept_to_itself_is_found_at_the_next_use(running):
    """Many jobs log a failed unit and go on, so the error never reaches the
    context. The next open meets the broken database and replaces it."""
    with running.lake() as lake:
        try:
            lake.con.execute("CREATE TABLE scratch AS SELECT * FROM range(1000)")
            lake.con.execute("PRAGMA debug_checkpoint_abort='before_header'")
            lake.con.execute("FORCE CHECKPOINT")
        except duckdb.Error:
            pass
    with running.lake() as lake:
        assert lake.con.execute("SELECT 1").fetchall() == [(1,)]
    assert running.lake_problem is None


def test_an_ordinary_error_does_not_close_a_good_lake(running):
    with pytest.raises(duckdb.CatalogException), running.lake() as lake:
        lake.con.execute("SELECT * FROM no_such_table")
    assert running.lake_problem is None and running.started


def test_the_readiness_probe_turns_red_while_the_database_is_lost(settings):
    app = create_app(settings)
    with TestClient(app, client=LOOPBACK, headers=AUTH, base_url="http://127.0.0.1") as client:
        assert client.get("/api/health/ready").status_code == 200
        context = app.state.services.context
        with context.lake():
            with pytest.raises(duckdb.FatalException):
                _lose_the_lake(context)
            assert client.get("/api/health/ready").status_code == 503
            blocks = client.get("/api/health/report").json()["degraded_blocks"]
            assert blocks[0]["block"] == "lake"
