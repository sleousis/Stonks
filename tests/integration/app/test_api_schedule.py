"""Scheduling over the API: Prometheus metrics (scrape token or loopback),
readiness and liveness probes, the schedule (next and recent runs), an
audited run-now, and the in-process scheduler hosted by the lifespan."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import DEFAULT_OWNER_ID
from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.schedule import ScheduleService
from stonks.app.services import Services
from stonks.engine.settings import EngineBookSettings
from stonks.scheduling.config import IntervalTriggerConfig, JobConfig, SchedulerConfig
from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH, LOOPBACK, REMOTE

METRICS_TOKEN = "scrape-token-4242"


def _config(tmp_path, backend: str = "local") -> SchedulerConfig:
    return SchedulerConfig(
        backend=backend,  # type: ignore[arg-type]
        lock_path=tmp_path / "scheduler.lock",
        watchdog_seconds=0.05,
        jobs=[
            JobConfig(
                name="health",
                action="health",
                trigger=IntervalTriggerConfig(every_minutes=10_000),
            ),
        ],
    )


def _services(settings, fake_source, config: SchedulerConfig) -> Services:
    settings.api.allowed_hosts = ["testserver"]
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    svc = Services.create(ctx)
    svc.schedule = ScheduleService(ctx, config=config)
    svc.schedule.bind(svc)
    return svc


@pytest.fixture
def services(settings, seeded, fake_source, tmp_path):
    return _services(settings, fake_source, _config(tmp_path))


@pytest.fixture
def client(settings, services):
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        yield c


@pytest.fixture
def remote(settings, services):
    with TestClient(create_app(settings, services=services), client=REMOTE) as c:
        yield c


# ---- metrics ------------------------------------------------------------------------


def test_metrics_open_on_loopback_without_a_scrape_token(client, monkeypatch):
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert "stonks_" in resp.text


def test_metrics_refused_remotely_without_a_token(remote):
    resp = remote.get("/metrics")
    assert resp.status_code == 401
    # The API token is not a scrape credential unless it's configured as one.
    assert remote.get("/metrics", headers=AUTH).status_code == 401


def test_metrics_scrape_token(settings, services, monkeypatch):
    monkeypatch.setenv("STONKS_METRICS_TOKEN", METRICS_TOKEN)
    app = create_app(settings, services=services)
    with TestClient(app, client=REMOTE) as remote:
        ok = remote.get("/metrics", headers={"Authorization": f"Bearer {METRICS_TOKEN}"})
        assert ok.status_code == 200
        assert remote.get("/metrics").status_code == 401
        bad = remote.get("/metrics", headers={"Authorization": "Bearer nope"})
        assert bad.status_code == 401


def test_metrics_loopback_can_be_closed(settings, services, monkeypatch):
    monkeypatch.setenv("STONKS_METRICS_TOKEN", METRICS_TOKEN)
    monkeypatch.setenv("STONKS_METRICS_ALLOW_LOOPBACK", "false")
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        assert c.get("/metrics").status_code == 401
        ok = c.get("/metrics", headers={"Authorization": f"Bearer {METRICS_TOKEN}"})
        assert ok.status_code == 200


def test_metrics_not_in_the_openapi_spec(client):
    assert "/metrics" not in client.get("/openapi.json").json()["paths"]


# ---- probes -------------------------------------------------------------------------


def test_probes_are_public(remote):
    live = remote.get("/api/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"
    ready = remote.get("/api/health/ready")
    assert ready.status_code == 200, ready.text
    assert ready.json()["checks"] == {"state": "ok", "lake": "ok"}


def test_readiness_fails_without_leaking_paths(settings, services, tmp_path):
    with TestClient(create_app(settings, services=services), client=REMOTE) as remote:
        settings.lake.path.unlink()
        resp = remote.get("/api/health/ready")
    assert resp.status_code == 503
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert "lake" in resp.json()["detail"]
    assert str(tmp_path) not in resp.text


# ---- schedule -----------------------------------------------------------------------


def test_schedule_lists_jobs_and_recent_runs(client):
    resp = client.get("/api/schedule")
    assert resp.status_code == 200
    body = resp.json()
    assert body["hosted"] is False
    [job] = body["jobs"]
    assert job["name"] == "health"
    assert job["action"] == "health"
    assert job["next_run_at"] is not None
    # The seeded trading run was started outside the scheduler.
    assert {r["origin"] for r in body["recent"]} == {"outside"}


def _sessions_at(settings, fake_source, tmp_path, now):
    svc = _services(settings, fake_source, _config(tmp_path))
    svc.schedule = ScheduleService(svc.context, config=_config(tmp_path), clock=lambda: now)
    svc.schedule.bind(svc)
    with TestClient(create_app(settings, services=svc), client=LOOPBACK) as c:
        return c.get("/api/schedule").json()["market"]


def test_schedule_gives_todays_and_the_next_market_session(settings, seeded, fake_source, tmp_path):
    from datetime import UTC, datetime

    # Friday 2026-09-25, 12:00 UTC: before the NYSE open (13:30 UTC in summer).
    market = _sessions_at(settings, fake_source, tmp_path, datetime(2026, 9, 25, 12, tzinfo=UTC))
    assert market["calendar"] == "XNYS" and market["is_open"] is False
    today = market["today"]
    assert today["date"] == "2026-09-25"
    assert today["open"].startswith("2026-09-25T13:30:00")
    assert today["close"].startswith("2026-09-25T20:00:00")
    assert today["pre_open"].startswith("2026-09-25T13:00:00")
    assert market["next"]["date"] == "2026-09-28"
    assert market["next"]["open"].startswith("2026-09-28T13:30:00")


def test_schedule_has_no_session_today_on_a_weekend(settings, seeded, fake_source, tmp_path):
    from datetime import UTC, datetime

    market = _sessions_at(settings, fake_source, tmp_path, datetime(2026, 9, 26, 15, tzinfo=UTC))
    assert market["today"] is None and market["is_open"] is False
    assert market["next"]["date"] == "2026-09-28"


def _scheduled(runs: list[dict]) -> list[dict]:
    """Runs the scheduler started (not the seeded trading run)."""
    return [r for r in runs if r["origin"] != "outside"]


def test_run_now_is_audited_and_recorded(client, settings):
    resp = client.post("/api/schedule/health/run-now", json={"reason": "by hand"}, headers=AUTH)
    assert resp.status_code == 202, resp.text
    started = resp.json()
    assert started["job"] == "health"
    assert started["run_key"].startswith("manual:")

    deadline = time.monotonic() + 30
    runs: list[dict] = []
    while time.monotonic() < deadline:
        runs = _scheduled(client.get("/api/schedule").json()["recent"])
        if runs and runs[0]["status"] not in ("running",):
            break
        time.sleep(0.05)
    assert runs and runs[0]["run_key"] == started["run_key"]
    assert runs[0]["status"] in ("succeeded", "skipped", "failed")

    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT actor, target_id FROM audit_log WHERE action = 'schedule.run_now'")
    assert [(r["actor"], r["target_id"]) for r in rows] == [(f"user:{DEFAULT_OWNER_ID}", "health")]


def test_run_now_needs_the_token_and_a_known_job(client):
    assert (
        client.post("/api/schedule/health/run-now", json={"reason": "by hand"}).status_code == 401
    )
    unknown = client.post("/api/schedule/nope/run-now", json={"reason": "by hand"}, headers=AUTH)
    assert unknown.status_code == 404


# ---- hosted scheduler ---------------------------------------------------------------


def test_lifespan_hosts_the_in_process_scheduler(settings, seeded, fake_source, tmp_path):
    services = _services(settings, fake_source, _config(tmp_path, backend="in_process"))
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        assert c.get("/api/schedule").json()["hosted"] is True
        deadline = time.monotonic() + 10
        live = c.get("/api/health/live")
        while live.status_code != 200 and time.monotonic() < deadline:
            time.sleep(0.05)  # the scheduler thread registers itself on start
            live = c.get("/api/health/live")
        assert live.status_code == 200, live.text
        assert live.json()["checks"] == {"process": "ok", "scheduler": "ok"}
    assert services.schedule.handle is None  # stopped with the app


def test_schedule_says_when_each_job_runs_in_plain_words(client):
    [job] = client.get("/api/schedule", headers=AUTH).json()["jobs"]
    assert job["trigger"] == "every 10000 min"
    assert job["trigger_text"] == "Every 10000 minutes"


# ---- runs started outside the scheduler ---------------------------------------------


def _tick_config(tmp_path) -> SchedulerConfig:
    config = _config(tmp_path)
    config.jobs.append(
        JobConfig(
            name="nightly_trading_run",
            action="tick",
            trigger=IntervalTriggerConfig(every_minutes=10_000),
        )
    )
    return config


def _seeded_ticks(settings) -> set[str]:
    with SqliteState(settings.state.path) as state:
        return {
            r["id"] for r in state.sql("SELECT id FROM tick_runs") if not r["id"].endswith("_x")
        } - {"tick_2026-09-16_a", "tick_2026-09-18_b", "tick_2026-09-22_c", "tick_2026-09-24_d"}


def _add_tick_run(state: SqliteState, tick_id: str, started: str, status: str, **summary) -> None:
    state.execute(
        "INSERT INTO tick_runs (id, started_at, finished_at, status, summary_json)"
        " VALUES (?, ?, ?, ?, ?)",
        [tick_id, started, started, status, json.dumps(summary) if summary else None],
    )


def test_recent_runs_include_trading_runs_started_outside_the_schedule(
    settings, seeded, fake_source, tmp_path
):
    """A trading run started from the Orders page (or the command line) has
    no scheduled_runs row, but the schedule lists it so Recent runs and the
    job's Last run never say "No runs yet" after a run."""
    services = _services(settings, fake_source, _tick_config(tmp_path))
    with SqliteState(settings.state.path) as state:
        _add_tick_run(state, "tick_2026-09-16_a", "2026-09-16T21:00:00+00:00", "ok", dry_run=False)
        _add_tick_run(state, "tick_2026-09-18_b", "2026-09-18T21:00:00+00:00", "partial")
        _add_tick_run(
            state, "tick_2026-09-22_c", "2026-09-22T21:00:00+00:00", "error", error="boom"
        )
        # A trading run the scheduler started is listed once, as its scheduled run.
        _add_tick_run(state, "tick_2026-09-24_d", "2026-09-24T21:00:00+00:00", "ok")
        state.execute(
            "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, as_of,"
            " status, instance_id, started_at, finished_at, detail_json)"
            " VALUES ('r1', 'nightly_trading_run', 'tick', 'k1', ?, '2026-09-24', 'succeeded',"
            " 'i1', ?, ?, ?)",
            [
                "2026-09-24T21:00:00+00:00",
                "2026-09-24T21:00:00+00:00",
                "2026-09-24T21:01:00+00:00",
                json.dumps({"tick_id": "tick_2026-09-24_d"}),
            ],
        )
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        body = c.get("/api/schedule").json()
    recent = [r for r in body["recent"] if r["id"] not in _seeded_ticks(settings)]
    assert [(r["id"], r["origin"], r["status"]) for r in recent] == [
        ("r1", "schedule", "succeeded"),
        ("tick_2026-09-22_c", "outside", "failed"),
        ("tick_2026-09-18_b", "outside", "partial"),
        ("tick_2026-09-16_a", "outside", "succeeded"),
    ]
    outside = recent[1]
    assert outside["job_name"] == "nightly_trading_run"
    assert outside["action"] == "tick"
    assert outside["as_of"] == "2026-09-22"
    assert outside["error"] == "boom"
    assert outside["detail"]["tick_id"] == "tick_2026-09-22_c"
    # No order or fill counts: other people's books are not the reader's.
    assert "orders_placed" not in (outside["detail"] or {})


def test_recent_runs_respect_the_limit_across_both_sources(settings, seeded, fake_source, tmp_path):
    services = _services(settings, fake_source, _tick_config(tmp_path))
    with SqliteState(settings.state.path) as state:
        for day in range(1, 6):
            _add_tick_run(state, f"tick_2026-09-0{day}_x", f"2026-09-0{day}T21:00:00+00:00", "ok")
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        seeded_ticks = _seeded_ticks(settings)
        recent = c.get("/api/schedule", params={"limit": 2 + len(seeded_ticks)}).json()["recent"]
    assert [r["id"] for r in recent if r["id"] not in seeded_ticks] == [
        "tick_2026-09-05_x",
        "tick_2026-09-04_x",
    ]


def test_run_now_rows_say_they_were_started_by_hand(client):
    resp = client.post("/api/schedule/health/run-now", json={"reason": "by hand"}, headers=AUTH)
    assert resp.status_code == 202, resp.text
    deadline = time.monotonic() + 30
    runs: list[dict] = []
    while time.monotonic() < deadline:
        runs = _scheduled(client.get("/api/schedule").json()["recent"])
        if runs:
            break
        time.sleep(0.05)
    assert runs and runs[0]["origin"] == "run_now"


def test_schedule_says_whether_the_scheduler_is_running(client):
    assert client.get("/api/schedule").json()["running"] is False


def test_jobs_for_features_that_are_off_say_why(settings, seeded, fake_source, tmp_path):
    config = _config(tmp_path)
    for name, action in [
        ("engine_start", "engine_start"),
        ("options_live", "options_live"),
        ("options_strategies", "options_strategies"),
        ("broker_health", "broker_health"),
    ]:
        config.jobs.append(
            JobConfig(name=name, action=action, trigger=IntervalTriggerConfig(every_minutes=60))
        )
    for name, params in [("price_alerts", {}), ("price_alerts_intraday", {"intraday": True})]:
        config.jobs.append(
            JobConfig(
                name=name,
                action="price_alerts",
                params=params,
                trigger=IntervalTriggerConfig(every_minutes=60),
            )
        )
    services = _services(settings, fake_source, config)
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        jobs = {j["name"]: j["off_reason"] for j in c.get("/api/schedule").json()["jobs"]}
    assert jobs == {
        "health": None,
        "price_alerts": None,
        "price_alerts_intraday": "checked_in_app",
        "engine_start": "no_intraday_portfolio",
        "options_live": "no_live_portfolio",
        "options_strategies": "no_option_strategies",
        "broker_health": "no_gateway",
    }


def test_intraday_jobs_say_what_keeps_them_from_running(settings, seeded, fake_source, tmp_path):
    """Intraday trading ships on (REQ-LEAD-INTRA-2), so an install that
    trades nothing during the day still reads that its jobs do nothing."""
    ran = _services(settings, fake_source, _config(tmp_path)).schedule

    def off(action: str) -> str | None:
        return ran._off_reason(action, {"live_portfolio": False})

    assert off("engine_start") == off("engine_stop") == "no_intraday_portfolio"
    settings.engine.books = [
        EngineBookSettings(id="day", portfolio_id="pf_default", strategies=["intraday_orb"])
    ]
    assert off("engine_start") is None and off("stream_final") is None
    assert off("options_live") == "no_live_portfolio"
    settings.production.options.live = False
    assert off("options_live") == "options_off"
    settings.streaming.enabled = False
    assert off("engine_start") == off("stream_final") == "live_prices_off"
    settings.engine.enabled = False
    assert off("engine_start") == "engine_off"


def test_runs_here_matches_the_schedule_without_working_out_fire_times(
    settings, seeded, fake_source, tmp_path, monkeypatch
):
    """The status board asks only whether a job runs here; that answer
    agrees with the schedule page and never computes a next fire time."""
    config = _config(tmp_path)
    config.jobs.append(
        JobConfig(
            name="engine_start",
            action="engine_start",
            trigger=IntervalTriggerConfig(every_minutes=60),
        )
    )
    services = _services(settings, fake_source, config)
    from stonks.scheduling import triggers

    def no_fire(*args, **kwargs):
        raise AssertionError("runs_here worked out a fire time")

    monkeypatch.setattr(triggers.Trigger, "next_fire", no_fire)
    assert services.schedule.runs_here("health") is True
    assert services.schedule.runs_here("engine_start") is False  # no intraday portfolio
    assert services.schedule.runs_here("backup") is False  # not scheduled


def test_a_run_now_in_progress_is_not_a_running_scheduler(services):
    """Run now from the console runs on serve's own thread: no scheduler
    heartbeat, so the page must not claim a scheduler service runs."""
    from datetime import UTC, datetime

    from stonks.app.schedule import ScheduledRunView

    now = datetime.now(UTC)
    run = ScheduledRunView(
        id="r1",
        job_name="health",
        action="health",
        run_key=f"manual:{now.isoformat()}",
        scheduled_for=now,
        as_of=None,
        status="running",
        catch_up=False,
        started_at=now,
        finished_at=None,
        detail=None,
        error=None,
        origin="run_now",
    )
    schedule = services.schedule
    assert schedule._scheduler_running(schedule._store(), [run], now) is False
    scheduled = run.model_copy(update={"origin": "schedule", "run_key": "fire:1"})
    assert schedule._scheduler_running(schedule._store(), [scheduled], now) is True


def test_live_and_learning_jobs_say_why_on_a_no_broker_install(
    settings, seeded, fake_source, tmp_path
):
    config = _config(tmp_path)
    for name, action in [
        ("live_sod_check", "live_reconcile"),
        ("live_submit", "live_submit"),
        ("live_stops", "live_stops"),
        ("stop_watch", "stop_watch"),
        ("live_gate_days", "live_gate_days"),
        ("live_margin", "live_margin"),
        ("algo_slices", "algo_slices"),
        ("halt_cancels", "halt_cancels"),
        ("connections_sync", "connections_sync"),
        ("model_retrain", "model_retrain"),
    ]:
        config.jobs.append(
            JobConfig(name=name, action=action, trigger=IntervalTriggerConfig(every_minutes=60))
        )
    services = _services(settings, fake_source, config)
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        jobs = {j["name"]: j["off_reason"] for j in c.get("/api/schedule").json()["jobs"]}
    assert jobs == {
        "health": None,
        "live_sod_check": "no_live_portfolio",
        "live_submit": "no_live_portfolio",
        "live_stops": "no_live_portfolio",
        "stop_watch": "no_live_portfolio",
        "live_gate_days": "no_live_portfolio",
        "live_margin": "no_live_portfolio",
        "algo_slices": "no_live_portfolio",
        "halt_cancels": "no_live_portfolio",
        "connections_sync": "no_connections",
        "model_retrain": "no_learning_strategies",
    }


def test_a_broker_portfolio_turns_the_live_jobs_on(settings, seeded, fake_source, tmp_path):
    config = _config(tmp_path)
    config.jobs.append(
        JobConfig(
            name="live_submit",
            action="live_submit",
            trigger=IntervalTriggerConfig(every_minutes=60),
        )
    )
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = 'pf_default'")
    services = _services(settings, fake_source, config)
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        jobs = {j["name"]: j["off_reason"] for j in c.get("/api/schedule").json()["jobs"]}
    assert jobs["live_submit"] is None


# ---- 2026-12-06: the scheduler never ran on the Local PC install ---------------------


def test_a_failed_liveness_read_is_unknown_not_stopped(services, monkeypatch):
    """A slow or locked state DB must not show a live scheduler as Stopped."""
    from datetime import UTC, datetime

    import stonks.app.schedule as schedule_mod

    def boom(*_a, **_k):
        raise TimeoutError("database is locked")

    monkeypatch.setattr(schedule_mod, "scheduler_liveness", boom)
    schedule = services.schedule
    assert schedule._scheduler_running(schedule._store(), [], datetime.now(UTC)) is None


def test_a_dead_hosted_scheduler_thread_is_not_hosted(services):
    import threading

    from stonks.scheduling.in_process import SchedulerHandle

    dead = threading.Thread(target=lambda: None)
    dead.start()
    dead.join()
    services.schedule.handle = SchedulerHandle(scheduler=None, thread=dead, lock=None)
    try:
        assert services.schedule.overview().hosted is False
    finally:
        services.schedule.handle = None


def test_the_environment_makes_serve_host_the_scheduler(
    settings, seeded, fake_source, tmp_path, monkeypatch
):
    """``STONKS_SCHEDULER_BACKEND=in_process`` from the start script, since
    the Local PC install has no local config layer for ``[scheduler]``."""
    from stonks.config import load_settings

    (tmp_path / "s.toml").write_text("")
    monkeypatch.setenv("STONKS_SCHEDULER_BACKEND", "in_process")
    assert load_settings(tmp_path / "s.toml").scheduler.backend == "in_process"

    config = _config(tmp_path)
    config.backend = load_settings(tmp_path / "s.toml").scheduler.backend
    services = _services(settings, fake_source, config)
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as c:
        assert c.get("/api/schedule").json()["hosted"] is True


def test_a_bad_scheduler_backend_in_the_environment_is_refused(tmp_path, monkeypatch):
    from stonks.config import load_settings

    (tmp_path / "s.toml").write_text("")
    monkeypatch.setenv("STONKS_SCHEDULER_BACKEND", "cron")
    with pytest.raises(ValueError, match="backend"):
        load_settings(tmp_path / "s.toml")


def test_serve_without_any_scheduler_says_so_in_the_log(services, monkeypatch):
    """No scheduler hosted and none configured elsewhere: a warning, never silence."""
    from stonks.app import schedule as schedule_mod

    events: list[str] = []
    monkeypatch.setattr(schedule_mod._log, "warning", lambda event, **_k: events.append(event))
    monkeypatch.delenv("STONKS_API_URL", raising=False)
    services.schedule.stop_hosted()
    services.schedule.start_hosted()
    try:
        assert "scheduler.none" in events
    finally:
        services.schedule.stop_hosted()


# ---- Run now on a job that touches real money (owner decision OPS8) ----------------


def _live_submit_config(tmp_path) -> SchedulerConfig:
    config = _config(tmp_path)
    config.jobs.append(
        JobConfig(
            name="live_submit",
            action="live_submit",
            trigger=IntervalTriggerConfig(every_minutes=10_000),
        )
    )
    return config


def _real_money_book(settings) -> str:
    from stonks.accounts import PortfolioRepository, Role, Scope
    from stonks.production.live.stages import change_stage

    with SqliteState(settings.state.path) as state:
        owner = Scope(user_id=DEFAULT_OWNER_ID, role=Role.ADMIN)
        pid = PortfolioRepository(state).create(owner, name="Real", kind="broker").id
        for stage in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state,
                pid,
                stage,
                actor="t",
                reason="setup",
                gate_report={"target": stage, "passed": True},
            )
    return pid


def test_run_now_on_a_live_job_needs_a_reason_and_run_live_job(
    settings, seeded, fake_source, tmp_path
):
    """REQ-OPS-SCHED-21."""
    services = _services(settings, fake_source, _live_submit_config(tmp_path))
    pid = _real_money_book(settings)
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as client:
        jobs = {j["name"]: j for j in client.get("/api/schedule", headers=AUTH).json()["jobs"]}
        assert jobs["live_submit"]["live_portfolios"] == [{"id": pid, "name": "Real"}]
        assert jobs["health"]["live_portfolios"] == []
        url = "/api/schedule/live_submit/run-now"
        bare = client.post(url, json={"reason": "by hand"}, headers=AUTH)
        assert bare.status_code == 422 and "RUN LIVE JOB" in bare.json()["detail"]
        assert "Real" in bare.json()["detail"]
        no_reason = client.post(url, json={"confirmation": "RUN LIVE JOB"}, headers=AUTH)
        assert no_reason.status_code == 422
        ok = client.post(
            url, json={"confirmation": "RUN LIVE JOB", "reason": "missed the open"}, headers=AUTH
        )
        assert ok.status_code == 202, ok.text
    with SqliteState(settings.state.path) as state:
        [row] = state.sql(
            "SELECT details_json FROM audit_log WHERE action = 'schedule.run_now'"
            " AND target_id = 'live_submit'"
        )
    details = json.loads(row["details_json"])
    assert details["live_portfolios"] == [pid] and details["reason"] == "missed the open"


def test_run_now_on_a_live_job_needs_no_phrase_without_real_money(
    settings, seeded, fake_source, tmp_path
):
    services = _services(settings, fake_source, _live_submit_config(tmp_path))
    with TestClient(create_app(settings, services=services), client=LOOPBACK) as client:
        resp = client.post(
            "/api/schedule/live_submit/run-now", json={"reason": "by hand"}, headers=AUTH
        )
        assert resp.status_code == 202, resp.text


def _public_market_at(settings, fake_source, tmp_path, now):
    svc = _services(settings, fake_source, _config(tmp_path))
    svc.schedule = ScheduleService(svc.context, config=_config(tmp_path), clock=lambda: now)
    svc.schedule.bind(svc)
    with TestClient(create_app(settings, services=svc), client=REMOTE) as c:
        return c.get("/api/schedule/market")


def test_market_hours_are_public_and_cacheable(settings, seeded, fake_source, tmp_path):
    """The signed-out landing page shows the real session (no principal, remote peer)."""
    from datetime import UTC, datetime

    # Friday 2026-09-25 14:00 UTC: the NYSE is open.
    resp = _public_market_at(settings, fake_source, tmp_path, datetime(2026, 9, 25, 14, tzinfo=UTC))
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "public, max-age=300"
    body = resp.json()
    assert set(body) == {"calendar", "time_zone", "is_open", "today", "next"}
    assert body["time_zone"] == "America/New_York"
    assert body["is_open"] is True
    assert body["today"]["open"].startswith("2026-09-25T13:30:00")
    assert body["next"]["date"] == "2026-09-28"


def test_market_hours_skip_holidays(settings, seeded, fake_source, tmp_path):
    from datetime import UTC, datetime

    # Thursday 2026-11-26 is Thanksgiving; Friday 27 is an early close (13:00 New York).
    resp = _public_market_at(
        settings, fake_source, tmp_path, datetime(2026, 11, 26, 15, tzinfo=UTC)
    )
    body = resp.json()
    assert body["today"] is None and body["is_open"] is False
    assert body["next"]["date"] == "2026-11-27"
    assert body["next"]["close"].startswith("2026-11-27T18:00:00")


def _running_row(settings, job: str, started: str, run_key: str = "fire:1") -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, as_of,"
            " status, catch_up, actor, instance_id, started_at)"
            " VALUES (?, ?, ?, ?, ?, '2026-12-12', 'running', 0, 'service:scheduler', 'i1', ?)",
            [f"srun_{run_key}", job, job, run_key, started, started],
        )


def test_run_now_refuses_a_job_that_is_already_running(client, settings):
    """REQ-OPS-SCHED-22: a second run of a running job is refused, saying
    when the running one started, and nothing is started or audited."""
    from datetime import UTC, datetime, timedelta

    started = (datetime.now(UTC) - timedelta(minutes=7)).replace(microsecond=0)
    _running_row(settings, "health", started.isoformat())
    resp = client.post("/api/schedule/health/run-now", json={"reason": "by hand"}, headers=AUTH)
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert "already running" in detail
    assert started.strftime("%Y-%m-%d %H:%M UTC") in detail
    with SqliteState(settings.state.path) as state:
        audited = state.sql("SELECT 1 FROM audit_log WHERE action = 'schedule.run_now'")
        runs = state.sql("SELECT run_key FROM scheduled_runs WHERE job_name = 'health'")
    assert audited == []
    assert [r["run_key"] for r in runs] == ["fire:1"]


def test_a_running_row_left_by_a_crash_a_day_ago_does_not_block_run_now(client, settings):
    from datetime import UTC, datetime, timedelta

    old = datetime.now(UTC) - timedelta(days=2)
    _running_row(settings, "health", old.isoformat())
    resp = client.post("/api/schedule/health/run-now", json={"reason": "by hand"}, headers=AUTH)
    assert resp.status_code == 202, resp.text


def test_another_jobs_running_row_does_not_block_run_now(client, settings):
    from datetime import UTC, datetime

    _running_row(settings, "backup", datetime.now(UTC).isoformat())
    resp = client.post("/api/schedule/health/run-now", json={"reason": "by hand"}, headers=AUTH)
    assert resp.status_code == 202, resp.text


# ---- REQ-PORT-TICK-19: a missed trading run shows within 15 minutes ------------------


def _tick_schedule(settings, fake_source, tmp_path, now):
    from datetime import time as clock_time

    from stonks.scheduling.config import DailyTriggerConfig

    config = SchedulerConfig(
        backend="local",
        lock_path=tmp_path / "scheduler.lock",
        jobs=[
            JobConfig(
                name="tick",
                action="tick",
                trigger=DailyTriggerConfig(at=clock_time(21, 0)),
            ),
        ],
    )
    svc = _services(settings, fake_source, config)
    svc.schedule = ScheduleService(svc.context, config=config, clock=lambda: now)
    svc.schedule.bind(svc)
    return svc.schedule


def test_a_trading_run_that_did_not_run_shows_15_minutes_after_it_was_due(
    settings, seeded, fake_source, tmp_path
):
    from datetime import UTC, datetime

    early = _tick_schedule(
        settings, fake_source, tmp_path, datetime(2026, 9, 25, 21, 10, tzinfo=UTC)
    )
    store = early._store()
    # Started after the run of the day before was due, so only today's counts.
    store.register_instance("inst1", host="h", pid=1, now=datetime(2026, 9, 25, 12, tzinfo=UTC))
    assert early.overview().missed_trading_run is None  # only 10 minutes late

    late = _tick_schedule(
        settings, fake_source, tmp_path, datetime(2026, 9, 25, 21, 16, tzinfo=UTC)
    )
    missed = late.overview().missed_trading_run
    assert missed is not None
    assert missed.job == "tick" and missed.reason == "did not run"
    assert missed.due_at == datetime(2026, 9, 25, 21, 0, tzinfo=UTC)
    assert missed.as_of.isoformat() == "2026-09-25"


def test_a_finished_trading_run_is_not_missed(settings, seeded, fake_source, tmp_path):
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 9, 25, 21, 30, tzinfo=UTC)
    schedule = _tick_schedule(settings, fake_source, tmp_path, now)
    store = schedule._store()
    store.register_instance("inst1", host="h", pid=1, now=datetime(2026, 9, 1, tzinfo=UTC))
    spec = next(s for s in schedule._specs() if s.action == "tick")
    fire = spec.trigger.last_fire_at_or_before(now, timedelta(days=2))
    run_id = store.claim(spec, fire, instance_id="inst1", now=now, catch_up=False)
    store.finish(run_id, "succeeded", now=now)
    assert schedule.overview().missed_trading_run is None


def test_no_missed_run_before_any_scheduler_ever_ran(settings, seeded, fake_source, tmp_path):
    from datetime import UTC, datetime

    schedule = _tick_schedule(
        settings, fake_source, tmp_path, datetime(2026, 9, 25, 22, tzinfo=UTC)
    )
    assert schedule.overview().missed_trading_run is None


# ---- REQ-OPS-SCHED-23: one job's last runs ------------------------------------------


def _finished_row(
    settings,
    job: str,
    n: int,
    *,
    status: str = "succeeded",
    run_key: str | None = None,
    detail: dict | None = None,
    error: str | None = None,
) -> str:
    from datetime import UTC, datetime, timedelta

    started = datetime(2026, 12, 1, 5, 0, tzinfo=UTC) + timedelta(hours=n)
    finished = started + timedelta(seconds=90)
    key = run_key or f"fire:{n}"
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, as_of,"
            " status, catch_up, instance_id, started_at, finished_at, detail_json, error)"
            " VALUES (?, ?, ?, ?, ?, '2026-12-01', ?, 0, 'i1', ?, ?, ?, ?)",
            [
                f"srun_{job}_{n}",
                job,
                job,
                key,
                started.isoformat(),
                status,
                started.isoformat(),
                finished.isoformat(),
                json.dumps(detail) if detail is not None else None,
                error,
            ],
        )
    return key


def test_a_jobs_history_lists_its_last_30_runs(client, settings):
    for n in range(35):
        _finished_row(settings, "health", n)
    _finished_row(settings, "backup", 99)
    resp = client.get("/api/schedule/jobs/health/runs", headers=AUTH)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["job"] == "health" and body["action"] == "health"
    runs = body["runs"]
    assert len(runs) == 30
    assert {r["job_name"] for r in runs} == {"health"}
    assert runs[0]["run_key"] == "fire:34"  # newest first
    assert runs[0]["status"] == "succeeded"
    assert runs[0]["duration_seconds"] == 90
    assert runs[0]["actor"] == "scheduler"
    assert client.get("/api/schedule/jobs/nope/runs", headers=AUTH).status_code == 404


def test_a_run_now_names_the_admin_to_admins_only(client, services, settings):
    key = _finished_row(settings, "health", 1, run_key="manual:2026-12-01T06:00:00+00:00")
    with SqliteState(settings.state.path) as state:
        from stonks.accounts import AuditLog

        AuditLog(state).record(
            f"user:{DEFAULT_OWNER_ID}",
            "schedule.run_now",
            "scheduled_job",
            "health",
            details={"run_key": key, "reason": "by hand"},
        )
    [run] = client.get("/api/schedule/jobs/health/runs", headers=AUTH).json()["runs"]
    assert run["actor"] == "admin" and run["origin"] == "run_now"
    assert run["actor_name"]
    [plain] = services.schedule.job_runs("health", admin=False).runs
    assert plain.actor == "admin" and plain.actor_name is None


def test_a_failed_run_gives_the_plain_sentence_and_the_raw_error_to_admins(services, settings):
    store = services.runner.store
    job = store.create("backup", {})
    store.finish(
        job.id,
        "failed",
        error="The backup could not finish. Ask an admin to look at the details.",
        error_detail="OSError: [Errno 28] No space left on device: 'C:/data/backups'",
    )
    _finished_row(
        settings,
        "health",
        1,
        status="failed",
        detail={"job_id": job.id, "error": "OSError: [Errno 28] No space left"},
        error="OSError: [Errno 28] No space left on device: 'C:/data/backups'",
    )
    [plain] = services.schedule.job_runs("health", admin=False).runs
    assert plain.error == "The backup could not finish. Ask an admin to look at the details."
    assert plain.error_detail is None
    [admin] = services.schedule.job_runs("health", admin=True).runs
    assert admin.error == plain.error
    assert "No space left on device" in (admin.error_detail or "")


def test_the_recent_runs_hide_raw_errors_from_non_admins_too(services, settings):
    store = services.runner.store
    job = store.create("backup", {})
    store.finish(job.id, "failed", error="The backup failed.", error_detail="Trace: secret path")
    _finished_row(
        settings, "health", 1, status="failed", detail={"job_id": job.id}, error="Trace: secret"
    )
    [run] = [r for r in services.schedule.overview(admin=False).recent if r.origin != "outside"]
    assert run.error == "The backup failed." and run.error_detail is None
