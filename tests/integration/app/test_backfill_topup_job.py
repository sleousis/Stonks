"""The ``backfill_topup`` scheduler job: the backfill's daily top-up phase
run as a lake-writer job inside the app, on the ``api``, ``in_process``
and ``local`` backends, off by default. A fake vendor, no network."""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.api import create_app
from stonks.app.backfill_topup import (
    BackfillTopupRequest,
    BackfillTopupView,
    run_topup,
)
from stonks.app.context import AppContext
from stonks.app.drain import wait_until
from stonks.app.errors import ConfigurationError, ValidationError
from stonks.app.services import Services
from stonks.autodeploy.contract import DrainRequest
from stonks.config_overrides.apply import apply_overrides
from stonks.ingest.backfill.service import build_runner, make_pipeline_factory
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import BackfillState
from stonks.ingest.quality_config import DataQualityConfig
from stonks.scheduling.api_backend import API_ACTIONS, ApiExecutor
from stonks.scheduling.api_client import SchedulerApiClient
from stonks.scheduling.config import SchedulerConfig, default_jobs
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS, InProcessExecutor
from stonks.scheduling.jobs import backfill_topup_body, backfill_topup_outcome, build_job_specs
from stonks.scheduling.local import LOCAL_ACTIONS, LocalExecutor
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.conftest import API_TOKEN
from tests.integration.app.test_scheduling_backends import BASE, _ctx, bridge
from tests.integration.test_backfill_runner import Clock, FakeVendor

#: Thursday: the top-up covers Friday the 9th (the day the history was
#: fetched) to Wednesday the 14th: four weekdays for US, and the weekend
#: too for CC.
FIRE = date(2026, 10, 15)
UNITS = 4 + 6


@pytest.fixture
def vendor() -> FakeVendor:
    return FakeVendor()


@pytest.fixture
def paid(settings):
    """The settings of a paid install: the top-up needs the All-in-one plan."""
    settings.ensure.plans["eodhd"] = "all_in_one"
    return settings


def _daily_done(settings, vendor: FakeVendor) -> None:
    """What the finished backfill leaves: symbols and daily history done on
    Friday the 9th (the separate backfill process, before the switch)."""
    clock = Clock(datetime(2026, 10, 9, 9, 0, tzinfo=UTC))
    clock.slept = []
    with DuckDBLake(settings.lake.path) as lake, SqliteState(settings.state.path) as state:
        lake.migrate()
        state.migrate()
        runner, _ = build_runner(
            source=vendor,
            lake=lake,
            state=BackfillState(state, clock=clock),
            settings=BackfillSettings(requests_per_minute=1000),
            make_pipeline=make_pipeline_factory(lake, DataQualityConfig(), 5e-4, clock=clock),
            phases=["symbols", "daily"],
            until_budget=True,
            clock=clock,
            sleep=clock.sleep,
        )
        assert runner.run().stopped == "finished"
    vendor.requests.clear()


def _aaa_days(settings) -> int:
    with DuckDBLake(settings.lake.path, read_only=True) as lake:
        return int(
            lake.con.execute(
                "SELECT COUNT(*) FROM bars WHERE ticker = 'AAA.US' AND timestamp >= '2026-10-12'"
            ).fetchone()[0]
        )


def _clock() -> Clock:
    c = Clock(datetime(2026, 10, 15, 3, 30, tzinfo=UTC))
    c.slept = []
    return c


# ---- the job definition ---------------------------------------------------------------


def test_the_job_is_defined_off_by_default_on_every_backend():
    job = next(j for j in default_jobs() if j.name == "backfill_topup")
    assert job.action == "backfill_topup"
    assert job.enabled is False
    assert job.trigger.type == "daily"
    assert job.params["phases"] == ["daily_topup"]
    for actions in (API_ACTIONS, IN_PROCESS_ACTIONS, LOCAL_ACTIONS):
        assert "backfill_topup" in actions.names()
    specs = build_job_specs(SchedulerConfig(), env={})
    assert "backfill_topup" not in {s.name for s in specs}


def test_an_admin_override_turns_the_job_on(settings):
    on, _ = apply_overrides(settings, {"scheduler.jobs.backfill_topup.enabled": True})
    specs = build_job_specs(on.scheduler, env={})
    assert "backfill_topup" in {s.name for s in specs}


def test_the_request_body_comes_from_the_job_params(settings):
    ctx, _ = _ctx(settings, None, "backfill_topup", FIRE, phases=["daily_topup"], max_calls=500)
    assert backfill_topup_body(ctx) == {"phases": ["daily_topup"], "max_calls": 500}
    bare, _ = _ctx(settings, None, "backfill_topup", FIRE)
    assert backfill_topup_body(bare) == {"phases": ["daily_topup"]}


def test_outcome_classification():
    done = {"stopped": "finished", "units_done": 3, "units_failed": 0, "calls": 300}
    assert backfill_topup_outcome("succeeded", None, done, "job_1").status == "succeeded"
    capped = {"stopped": "cap", "units_done": 1, "units_failed": 0, "calls": 100}
    assert backfill_topup_outcome("succeeded", None, capped, "job_1").status == "succeeded"
    lost = {"stopped": "finished", "units_done": 2, "units_failed": 1, "calls": 300}
    out = backfill_topup_outcome("succeeded", None, lost, "job_1")
    assert out.status == "failed" and out.detail["units_failed"] == 1
    crashed = backfill_topup_outcome("failed", "boom", None, "job_2")
    assert crashed.status == "failed" and crashed.detail["error"] == "boom"


# ---- the core run -----------------------------------------------------------------------


def test_run_topup_stores_the_recent_days(paid, vendor):
    _daily_done(paid, vendor)
    with DuckDBLake(paid.lake.path) as lake, SqliteState(paid.state.path) as state:
        clock = _clock()
        view = run_topup(
            paid, lake, state, BackfillTopupRequest(), source=vendor, clock=clock, sleep=clock.sleep
        )
    assert isinstance(view, BackfillTopupView)
    assert view.stopped == "finished"
    assert view.phases == ["daily_topup"]
    # one bulk call per exchange and day it trades (9th to 14th), plus the
    # 8th once per exchange as the adjustment overlap
    assert view.units_done == UNITS and view.units_failed == 0
    assert vendor.requests.count("/eod-bulk-last-day/US") == 5
    assert _aaa_days(paid) == 3


def test_the_topup_tells_the_owner_of_a_holding_that_stopped_trading(paid, vendor):
    """REQ-LEAD-BRK-14: a holding outside the trading universe gets its
    prices here, so its owner hears the same night."""
    _daily_done(paid, vendor)
    with DuckDBLake(paid.lake.path) as lake, SqliteState(paid.state.path) as state:
        owner = UserRepository(state).create(display_name="Bob", role=Role.TRADER, actor="t").id
        pid = PortfolioRepository(state).create(
            Scope(user_id=owner, role=Role.TRADER), name="Linked", kind="broker"
        ).id  # fmt: skip
        state.execute(
            "INSERT INTO portfolio_snapshots (portfolio_id, as_of, taken_at, cash,"
            " positions_json, total_value) VALUES (?, '2026-10-14', 'x', 0, ?, 100)",
            [pid, '{"OLD.US": 3, "AAA.US": 1}'],
        )
        clock = _clock()
        run_topup(
            paid, lake, state, BackfillTopupRequest(), source=vendor, clock=clock, sleep=clock.sleep
        )
        [row] = state.sql("SELECT * FROM audit_log WHERE action = 'holding.not_trading'")
        assert (row["portfolio_id"], row["target_id"]) == (pid, "OLD.US")
        [sent] = state.sql("SELECT title FROM notification_outbox WHERE user_id = ?", [owner])
        assert "No longer trading: OLD.US" in sent["title"]


def test_run_topup_refuses_the_free_plan(settings, vendor):
    _daily_done(settings, vendor)
    with (
        DuckDBLake(settings.lake.path) as lake,
        SqliteState(settings.state.path) as state,
        pytest.raises(ConfigurationError, match="all_in_one"),
    ):
        run_topup(settings, lake, state, BackfillTopupRequest(), source=vendor)


def test_run_topup_refuses_unknown_phases(paid, vendor):
    _daily_done(paid, vendor)
    with (
        DuckDBLake(paid.lake.path) as lake,
        SqliteState(paid.state.path) as state,
        pytest.raises(ValidationError, match="unknown backfill phases"),
    ):
        run_topup(paid, lake, state, BackfillTopupRequest(phases=["nope"]), source=vendor)


def test_run_topup_on_a_state_without_backfill_tables(paid, vendor, tmp_path):
    with DuckDBLake(paid.lake.path) as lake:
        lake.migrate()
        bare = SqliteState(tmp_path / "bare.sqlite")
        try:
            with pytest.raises(ConfigurationError, match="db init"):
                run_topup(paid, lake, bare, BackfillTopupRequest(), source=vendor)
        finally:
            bare.close()


# ---- the three backends -----------------------------------------------------------------


def _services(settings, vendor) -> Services:
    svc = Services.create(AppContext(settings))
    svc.backfill_topup.use_source(lambda: vendor, clock=_clock())
    return svc


def test_in_process_backend_runs_on_the_lake_writer_lane(paid, vendor):
    _daily_done(paid, vendor)
    svc = _services(paid, vendor)
    svc.start()
    try:
        ex = InProcessExecutor(svc)
        ctx, _ = _ctx(paid, ex, "backfill_topup", FIRE, phases=["daily_topup"])
        out = ex.execute(ctx)
    finally:
        svc.shutdown()
    assert out.status == "succeeded", out.detail
    assert out.detail["units_done"] == UNITS
    assert _aaa_days(paid) == 3


def test_api_backend_runs_through_the_api(paid, vendor, monkeypatch):
    monkeypatch.setenv("STONKS_API_TOKEN", API_TOKEN)
    _daily_done(paid, vendor)
    app = create_app(paid, services=_services(paid, vendor), sse_poll_seconds=0.02)
    with TestClient(app, client=("127.0.0.1", 50000)) as tc:
        ex = ApiExecutor(
            SchedulerApiClient(BASE, token=API_TOKEN, transport=bridge(tc)), poll_seconds=0.02
        )
        try:
            ctx, _ = _ctx(paid, ex, "backfill_topup", FIRE, phases=["daily_topup"])
            out = ex.execute(ctx)
        finally:
            ex.close()
    assert out.status == "succeeded", out.detail
    assert out.detail["units_done"] == UNITS
    assert _aaa_days(paid) == 3


def test_api_refuses_the_free_plan_before_queueing(settings, vendor, monkeypatch):
    monkeypatch.setenv("STONKS_API_TOKEN", API_TOKEN)
    _daily_done(settings, vendor)
    settings.api.allowed_hosts = ["testserver"]
    app = create_app(settings, services=_services(settings, vendor))
    with TestClient(app, client=("127.0.0.1", 50000)) as tc:
        resp = tc.post(
            "/api/ingest/backfill/topup",
            json={"reason": "a test"},
            headers={"Authorization": f"Bearer {API_TOKEN}"},
        )
    assert resp.status_code in (409, 422, 503), resp.text
    assert "all_in_one" in resp.text


def test_local_backend_runs_in_this_process(paid, vendor, monkeypatch):
    _daily_done(paid, vendor)
    import stonks.app.backfill_topup as topup

    clock = _clock()
    monkeypatch.setattr(topup, "default_source", lambda settings: vendor)
    monkeypatch.setattr(topup, "default_runtime", lambda: (clock, clock.sleep))
    ex = LocalExecutor()
    ctx, _ = _ctx(paid, ex, "backfill_topup", FIRE, phases=["daily_topup"])
    out = ex.execute(ctx)
    assert out.status == "succeeded", out.detail
    assert out.detail["units_done"] == UNITS
    assert _aaa_days(paid) == 3


@pytest.mark.usefixtures("no_trading_due")
def test_a_topup_parks_after_its_batch_and_goes_on_after_the_restart(paid, vendor, monkeypatch):
    """REQ-OPS-CD-48: the counts of both parts add up and no unit runs twice."""
    _daily_done(paid, vendor)
    waiting, release = threading.Event(), threading.Event()
    inner = vendor.fetch_bulk_eod

    def held(exchange, day):
        waiting.set()
        assert release.wait(30)
        return inner(exchange, day)

    monkeypatch.setattr(vendor, "fetch_bulk_eod", held)
    svc = _services(paid, vendor)
    svc.start()
    job = svc.backfill_topup.submit(BackfillTopupRequest())
    assert waiting.wait(30)
    svc.drain.start(DrainRequest(origin="deploy", reason="test"), actor="test")
    release.set()
    assert wait_until(lambda: svc.drain.status().state == "drained", 30)
    cursor = svc.runner.store.resume_of(job.id)
    # a day stopped in the middle of its write keeps its own cursor
    assert cursor["units_done"] < UNITS
    assert cursor["units_done"] + cursor["units_left"] == UNITS
    svc.drain.exit_hook = lambda: None
    svc.drain.exit()
    svc.shutdown(wait=True)

    fresh = _services(paid, vendor)
    fresh.start()
    fresh.drain.resume_after_start(background=False)
    try:
        assert wait_until(lambda: fresh.runner.store.get(job.id).is_terminal, 30)
        done = fresh.runner.store.get(job.id)
        assert done.status == "succeeded", done.error
        assert done.result["units_done"] == UNITS
        assert done.result["stopped"] == "finished"
    finally:
        fresh.shutdown()
    # the four US days and their overlap (CC comes first and parks)
    assert vendor.requests.count("/eod-bulk-last-day/US") == 5
    assert _aaa_days(paid) == 3
