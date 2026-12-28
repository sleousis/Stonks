"""Ops and scheduler wiring: server-side backups (a ``backup`` job kind),
scheduled backups and broker syncs on every backend, the notification
delivery worker, and the ``stonks backup`` / ``stonks schedule`` commands."""

from __future__ import annotations

import json
import threading
from datetime import UTC, date, datetime, timedelta

import httpx2
import pytest
from typer.testing import CliRunner

from stonks.app.backups import BACKUP_JOB, BackupResultView
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.config import Settings
from stonks.ops.backup import run_configured_backup
from stonks.scheduling.api_backend import API_ACTIONS, ApiExecutor
from stonks.scheduling.api_client import SchedulerApiClient
from stonks.scheduling.config import SchedulerConfig, default_jobs
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS, InProcessExecutor
from stonks.scheduling.jobs import JobSpec, RunContext, build_job_specs
from stonks.scheduling.local import LOCAL_ACTIONS
from stonks.scheduling.triggers import Fire, IntervalTrigger
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

AS_OF = date(2026, 9, 25)


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings(
        lake={"path": tmp_path / "data" / "lake.duckdb"},
        state={"path": tmp_path / "data" / "state.sqlite"},
        registry={"artifacts_dir": tmp_path / "data" / "artifacts"},
        notify={"backends": []},
        backup={"dir": tmp_path / "backups"},
    )
    s.lake.path.parent.mkdir(parents=True)
    with DuckDBLake(s.lake.path) as lake:
        lake.migrate()
    with SqliteState(s.state.path) as state:
        state.migrate()
    return s


def _ctx(settings, action: str, executor=None) -> RunContext:
    at = datetime(2026, 9, 25, 21, tzinfo=UTC)
    return RunContext(
        spec=JobSpec(action, action, IntervalTrigger(timedelta(minutes=60))),
        fire=Fire(at, AS_OF, AS_OF.isoformat()),
        run_id="srun_test",
        now=at,
        settings=settings,
        notifier=None,
        executor=executor,
    )


def test_configured_backup_goes_to_the_backup_dir(settings):
    result = run_configured_backup(settings)
    assert (settings.backup.dir / result.ref.id / "manifest.json").exists()


def test_backup_job_runs_in_the_server_process(settings):
    services = Services.create(AppContext(settings))
    services.start()
    try:
        job = services.backups.submit()
        final = services.runner.wait(job.id, timeout=60)
        assert final.status == "succeeded", final.error
        view = services.jobs.typed_result(job.id, BACKUP_JOB, BackupResultView)
        assert (settings.backup.dir / view.backup_id).is_dir()
    finally:
        services.shutdown()


def test_local_backup_and_sync_actions(settings):
    backup = LOCAL_ACTIONS.get("backup")(_ctx(settings, "backup"))
    assert backup.status == "succeeded"
    assert (settings.backup.dir / backup.detail["backup_id"]).is_dir()
    sync = LOCAL_ACTIONS.get("connections_sync")(_ctx(settings, "connections_sync"))
    assert sync.status == "succeeded" and sync.detail["connections"] == 0


def test_in_process_backup_and_sync_actions(settings):
    services = Services.create(AppContext(settings))
    services.start()
    try:
        ex = InProcessExecutor(services, timeout_seconds=60)
        out = IN_PROCESS_ACTIONS.get("backup")(_ctx(settings, "backup", ex))
        assert out.status == "succeeded", out.detail
        assert (settings.backup.dir / out.detail["backup_id"]).is_dir()
        sync = IN_PROCESS_ACTIONS.get("connections_sync")(_ctx(settings, "connections_sync", ex))
        assert sync.status == "succeeded"
    finally:
        services.shutdown()


def test_api_backup_action_starts_the_server_job(settings):
    seen: list[tuple[str, str]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/api/backups":
            return httpx2.Response(202, json={"id": "job_b", "status": "queued"})
        if request.url.path == "/api/jobs/job_b":
            return httpx2.Response(200, json={"id": "job_b", "status": "succeeded"})
        if request.url.path == "/api/backups/jobs/job_b/result":
            return httpx2.Response(200, json={"backup_id": "stonks-x", "pruned": []})
        return httpx2.Response(404)

    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token="t", transport=httpx2.MockTransport(handler)
    )
    ex = ApiExecutor(client, poll_seconds=0.0)
    out = API_ACTIONS.get("backup")(_ctx(settings, "backup", ex))
    assert out.status == "succeeded" and out.detail["backup_id"] == "stonks-x"
    assert seen[0] == ("POST", "/api/backups")


def test_default_jobs_include_backups_and_syncs_on_every_backend():
    names = {j.action for j in default_jobs()}
    assert {"backup", "connections_sync"} <= names
    config = SchedulerConfig()
    for actions in (LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS):
        build_job_specs(config, env={}, actions=actions.names())


def test_settings_carry_the_scheduler_config():
    assert Settings().scheduler == SchedulerConfig()
    s = Settings(scheduler={"catch_up": "none", "deliver_notifications": False})
    assert s.scheduler.catch_up == "none" and not s.scheduler.deliver_notifications


def test_delivery_worker_runs_on_its_own_thread_until_stopped(settings, monkeypatch):
    from stonks.scheduling import delivery

    passes: list[str] = []

    class FakeWorker:
        def __init__(self, state, channels, outbox):
            passes.append(threading.current_thread().name)

        def run_forever(self, stop, interval_seconds=5.0):
            stop.wait()

    monkeypatch.setattr(delivery, "DeliveryWorker", FakeWorker)
    handle = delivery.start_delivery_worker(settings)
    assert handle is not None
    handle.stop(timeout=5)
    assert passes == ["stonks-notify-delivery"]
    assert not handle.thread.is_alive()
    off = settings.model_copy(update={"scheduler": SchedulerConfig(deliver_notifications=False)})
    assert delivery.start_delivery_worker(off) is None


def test_cli_mounts_backup_and_schedule(settings, monkeypatch, tmp_path):
    import stonks.cli as cli

    monkeypatch.setattr(cli, "_settings", lambda: settings)
    runner = CliRunner()
    out = runner.invoke(cli.app, ["backup", "--help"])
    assert out.exit_code == 0 and "restore" in out.output and "prune" in out.output
    config = tmp_path / "cfg.toml"
    config.write_text(
        f'[state]\npath = {json.dumps(str(settings.state.path))}\n[scheduler]\nbackend = "local"\n',
        encoding="utf-8",
    )
    out = runner.invoke(cli.app, ["schedule", "--config", str(config), "next"])
    assert out.exit_code == 0, out.output
    assert "backend: local" in out.output and "connections_sync" in out.output
    out = runner.invoke(cli.app, ["schedule", "--config", str(config), "runs"])
    assert out.exit_code == 0, out.output


# ---- price alerts (roadmap 20.2) ------------------------------------------------------


def test_price_alerts_run_on_every_backend(settings):
    local = LOCAL_ACTIONS.get("price_alerts")(_ctx(settings, "price_alerts"))
    assert local.status == "succeeded" and local.detail["rules"] == 0
    services = Services.create(AppContext(settings))
    services.start()
    try:
        ex = InProcessExecutor(services, timeout_seconds=60)
        out = IN_PROCESS_ACTIONS.get("price_alerts")(_ctx(settings, "price_alerts", ex))
        assert out.status == "succeeded" and out.detail["checked"] == 0
    finally:
        services.shutdown()
    seen: list[tuple[str, str, bytes]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append((request.method, request.url.path, request.content))
        return httpx2.Response(
            200,
            json={
                "as_of": "2026-09-25",
                "rules": 2,
                "checked": 2,
                "fired": 1,
                "published": 1,
                "skipped_no_price": 0,
            },
        )

    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token="t", transport=httpx2.MockTransport(handler)
    )
    api = API_ACTIONS.get("price_alerts")(_ctx(settings, "price_alerts", ApiExecutor(client)))
    assert api.status == "succeeded" and api.detail["fired"] == 1
    assert seen[0][:2] == ("POST", "/api/price-alerts/evaluate")
    assert json.loads(seen[0][2]) == {"as_of": AS_OF.isoformat()}


def _intraday_ctx(settings, executor=None) -> RunContext:
    ctx = _ctx(settings, "price_alerts", executor)
    spec = JobSpec(
        "price_alerts_intraday",
        "price_alerts",
        IntervalTrigger(timedelta(minutes=1)),
        params={"intraday": True},
    )
    return RunContext(
        spec=spec,
        fire=ctx.fire,
        run_id=ctx.run_id,
        now=ctx.now,
        settings=settings,
        notifier=None,
        executor=executor,
    )


def test_intraday_price_alerts_skip_while_streaming_is_off(settings):
    """REQ-NOTIF-PRICE-12: the 1m check runs only while streaming is on."""
    off = _streaming(settings, enabled=False)
    for actions in (LOCAL_ACTIONS, IN_PROCESS_ACTIONS, API_ACTIONS):
        out = actions.get("price_alerts")(_intraday_ctx(off))
        assert out.status == "skipped" and "streaming" in out.detail["reason"]


def test_intraday_price_alerts_skip_while_the_app_streams(settings):
    """The app checks them itself, within seconds (REQ-LEAD-LIVE-1)."""
    assert settings.streaming.enabled and settings.streaming.run_in_app
    for actions in (LOCAL_ACTIONS, IN_PROCESS_ACTIONS, API_ACTIONS):
        out = actions.get("price_alerts")(_intraday_ctx(settings))
        assert out.status == "skipped" and "the app checks" in out.detail["reason"]


def _streaming(settings, **update):
    return settings.model_copy(update={"streaming": settings.streaming.model_copy(update=update)})


def test_intraday_price_alerts_run_for_a_stream_in_its_own_process(settings):
    on = _streaming(settings, enabled=True, run_in_app=False)
    local = LOCAL_ACTIONS.get("price_alerts")(_intraday_ctx(on))
    assert local.status == "succeeded" and local.detail["rules"] == 0
    seen: list[bytes] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.content)
        return httpx2.Response(
            200,
            json={
                "as_of": AS_OF.isoformat(),
                "rules": 0,
                "checked": 0,
                "fired": 0,
                "published": 0,
                "skipped_no_price": 0,
                "intraday": True,
            },
        )

    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token="t", transport=httpx2.MockTransport(handler)
    )
    api = API_ACTIONS.get("price_alerts")(_intraday_ctx(on, ApiExecutor(client)))
    assert api.status == "succeeded"
    assert json.loads(seen[0]) == {"as_of": AS_OF.isoformat(), "intraday": True}


def test_the_local_price_alert_job_reads_the_lake_read_only(settings, monkeypatch):
    """REQ-NOTIF-PRICE-16: the run never holds the lake writer."""
    import stonks.store.lake as lake_module

    opened: list[bool] = []
    real = lake_module.DuckDBLake

    class Spy(real):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs):
            opened.append(bool(kwargs.get("read_only")))
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(lake_module, "DuckDBLake", Spy)
    out = LOCAL_ACTIONS.get("price_alerts")(_ctx(settings, "price_alerts"))
    assert out.status == "succeeded"
    assert opened == [True]


# ---- screen alerts (roadmap 23.17) -----------------------------------------------------


def test_screen_alerts_run_on_every_backend(settings):
    local = LOCAL_ACTIONS.get("screen_alerts")(_ctx(settings, "screen_alerts"))
    assert local.status == "succeeded" and local.detail["alerts"] == 0
    services = Services.create(AppContext(settings))
    services.start()
    try:
        ex = InProcessExecutor(services, timeout_seconds=60)
        out = IN_PROCESS_ACTIONS.get("screen_alerts")(_ctx(settings, "screen_alerts", ex))
        assert out.status == "succeeded" and out.detail["ran"] == 0
    finally:
        services.shutdown()
    seen: list[tuple[str, str, bytes]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append((request.method, request.url.path, request.content))
        if request.url.path.endswith("/evaluate"):
            return httpx2.Response(202, json={"id": "job_1", "status": "queued"})
        if request.url.path == "/api/jobs/job_1":
            return httpx2.Response(200, json={"id": "job_1", "status": "succeeded"})
        return httpx2.Response(
            200,
            json={
                "as_of": "2026-09-25",
                "alerts": 2,
                "ran": 2,
                "baselines": 1,
                "fired": 1,
                "published": 1,
                "failed": 0,
            },
        )

    client = SchedulerApiClient(
        "http://127.0.0.1:8000", token="t", transport=httpx2.MockTransport(handler)
    )
    api = API_ACTIONS.get("screen_alerts")(_ctx(settings, "screen_alerts", ApiExecutor(client)))
    assert api.status == "succeeded" and api.detail["fired"] == 1
    assert seen[0][:2] == ("POST", "/api/screener/alerts/evaluate")
    assert json.loads(seen[0][2]) == {"as_of": AS_OF.isoformat()}
    assert seen[-1][1] == "/api/screener/alerts/runs/job_1/result"
