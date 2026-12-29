"""Every scheduled job is bounded (REQ-OPS-SCHED-19, REQ-QUAL-RES-7) and
trading jobs run on a lane research and maintenance jobs do not share
(REQ-OPS-SCHED-20)."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from stonks.notify import Notification, Notifier
from stonks.scheduling.config import JobConfig, SchedulerConfig, SessionTriggerConfig
from stonks.scheduling.jobs import JobOutcome, JobSpec, build_job_specs
from stonks.scheduling.local import LocalExecutor, register_action
from stonks.scheduling.runs import RunStore
from stonks.scheduling.scheduler import Scheduler
from stonks.scheduling.triggers import IntervalTrigger, SessionTrigger


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self.t = now

    def now(self) -> datetime:
        return self.t

    def advance(self, **kw: float) -> None:
        self.t += timedelta(**kw)


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, n: Notification) -> None:
        self.sent.append(n)


release = threading.Event()
started: list[str] = []


@register_action("test_hang")
def _hang(ctx):
    started.append(ctx.spec.name)
    release.wait(10)
    return JobOutcome("succeeded", {})


@register_action("test_quick")
def _quick(ctx):
    started.append(ctx.spec.name)
    return JobOutcome("succeeded", {})


class ProcessDied(BaseException):
    """Stands for a kill of the process: nothing on the way may catch it."""


@register_action("test_die")
def _die(ctx):
    raise ProcessDied


@pytest.fixture(autouse=True)
def _reset():
    release.clear()
    started.clear()
    yield
    release.set()


@pytest.fixture
def store(tmp_path) -> RunStore:
    s = RunStore(tmp_path / "state.sqlite")
    s.migrate()
    return s


def _utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def _job(name, action, minutes=30, **kw) -> JobSpec:
    return JobSpec(
        name=name,
        action=action,
        trigger=SessionTrigger("XNYS", offset=timedelta(minutes=minutes)),
        catch_up="none",
        **kw,
    )


class LanesExecutor(LocalExecutor):
    """The test actions on a backend that serializes lake writes itself
    (``in_process`` and ``api`` do), so the lanes run side by side."""

    concurrent_lanes = True


def _sched(store, specs, clock, notifier=None, executor=None, **cfg) -> Scheduler:
    return Scheduler(
        specs,
        store,
        settings=None,
        notifier=notifier or Recorder(),
        config=SchedulerConfig(**cfg),
        clock=clock,
        executor=executor,
    )


def _wait_started(name: str, seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while name not in started and time.monotonic() < deadline:
        time.sleep(0.01)


# ---- per-job timeout ---------------------------------------------------------------


def test_a_job_past_its_own_timeout_fails_alerts_and_frees_the_loop(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    notifier = Recorder()
    specs = [
        _job("slow", "test_hang", 30, timeout=timedelta(seconds=0.2)),
        _job("next", "test_quick", 40),
    ]
    s = _sched(store, specs, clock, notifier)
    s.start()
    clock.advance(hours=1)
    began = time.monotonic()
    results = s.run_pending()
    assert time.monotonic() - began < 5
    assert [(r.job_name, r.status) for r in results] == [("slow", "failed"), ("next", "succeeded")]
    run = store.get("slow", "2026-09-25")
    assert run.status == "failed" and run.detail["timed_out"] is True
    assert "timed out" in run.error
    assert [n.title for n in notifier.sent] == ["scheduled job slow failed"]


def test_the_global_timeout_bounds_a_job_without_its_own(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_job("slow", "test_hang")], clock, job_timeout_minutes=0.004)
    s.start()
    clock.advance(hours=1)
    [result] = s.run_pending()
    assert result.status == "failed" and result.detail["timed_out"] is True


def test_a_job_timeout_never_exceeds_the_global_one(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    spec = _job("slow", "test_hang", timeout=timedelta(hours=10))
    s = _sched(store, [spec], clock, job_timeout_minutes=0.004)
    s.start()
    clock.advance(hours=1)
    [result] = s.run_pending()
    assert result.detail["timed_out"] is True


def test_a_timed_out_job_is_not_retried_and_its_next_fire_waits_for_it(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    spec = JobSpec(
        name="slow",
        action="test_hang",
        trigger=IntervalTrigger(timedelta(minutes=5)),
        catch_up="none",
        retries=2,
        timeout=timedelta(seconds=0.2),
    )
    s = _sched(store, [spec], clock, retry_backoff_seconds=[0.01])
    s.start()
    clock.advance(minutes=6)
    [first] = s.run_pending()
    assert first.status == "failed" and started == ["slow"]
    clock.advance(minutes=5)
    [second] = s.run_pending()  # the first run's action still holds on
    assert second.status == "skipped"
    assert second.detail["reason"] == "previous_run_still_running"
    assert started == ["slow"]


def test_a_stop_signal_from_the_action_reaches_the_caller(store):
    """The helper thread must not turn a process death into a failed run:
    the run row stays open, so the next start handles it as a crash."""
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_job("dies", "test_die", 30)], clock)
    s.start()
    clock.advance(hours=1)
    with pytest.raises(ProcessDied):
        s.run_pending()
    assert store.get("dies", "2026-09-25").status == "running"


def test_job_config_timeout_reaches_the_spec():
    config = SchedulerConfig(
        jobs=[
            JobConfig(
                name="b",
                action="backup",
                trigger=SessionTriggerConfig(offset_minutes=30),
                timeout_minutes=45,
            )
        ]
    )
    [spec] = build_job_specs(config, env={})
    assert spec.timeout == timedelta(minutes=45)


# ---- the trading lane --------------------------------------------------------------


def test_trading_actions_get_the_trading_lane_by_default():
    config = SchedulerConfig()
    for job in config.jobs:
        job.enabled = True
    lanes = {s.action: s.lane for s in build_job_specs(config, env={})}
    assert lanes["tick"] == lanes["ingest_prices"] == lanes["live_submit"] == "trading"
    assert (
        lanes["backfill_refresh"]
        == lanes["backfill_topup"]
        == lanes["backup"]
        == lanes["lab_verify"]
        == "general"
    )
    assert {a for a, lane in lanes.items() if lane == "trading"} == {
        "ingest_metadata",
        "ingest_prices",
        "price_alerts",
        "price_check",
        "plans",
        "tick",
        "live_submit",
    }


def test_the_plans_wait_for_prices_and_never_hold_the_tick_for_long():
    """A plan buys at the day's closes, before the tick invests the money of
    a strategy plan (REQ-LEAD-PLAN-2). A plans run that hangs lets go."""
    config = SchedulerConfig()
    for job in config.jobs:
        job.enabled = True
    specs = {s.action: s for s in build_job_specs(config, env={})}
    assert specs["plans"].lane == specs["ingest_prices"].lane == specs["tick"].lane
    offsets = [specs[a].trigger.offset for a in ("ingest_prices", "price_check", "plans", "tick")]
    assert offsets == sorted(offsets) and len(set(offsets)) == 4
    assert specs["plans"].timeout is not None
    assert specs["plans"].timeout <= timedelta(minutes=10)


def test_the_price_check_waits_for_a_slow_price_ingest(store):
    """The default lanes put the split ingest, the price ingest, the price
    alerts, the price check and the tick on one lane, in that order: a slow
    price ingest holds them back instead of letting them read yesterday's lake."""
    config = SchedulerConfig()
    for job in config.jobs:
        job.enabled = True
    lanes = {s.action: s.lane for s in build_job_specs(config, env={})}
    clock = FakeClock(_utc(2026, 9, 25, 20))
    specs = [
        _job("ingest_metadata", "test_quick", 25, lane=lanes["ingest_metadata"]),
        _job("ingest_prices", "test_hang", 30, lane=lanes["ingest_prices"]),
        _job("price_alerts", "test_quick", 40, lane=lanes["price_alerts"]),
        _job("price_check", "test_quick", 42, lane=lanes["price_check"]),
        _job("tick", "test_quick", 45, lane=lanes["tick"]),
    ]
    s = _sched(store, specs, clock, executor=LanesExecutor(), poll_seconds=0.05)
    s.start()
    clock.advance(minutes=31)
    loop = threading.Thread(target=s.run_forever, daemon=True)
    loop.start()
    try:
        _wait_started("ingest_prices")
        clock.advance(minutes=20)  # the check and the tick are due now
        time.sleep(0.5)
        assert started == ["ingest_metadata", "ingest_prices"]
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while "tick" not in started and time.monotonic() < deadline:
        time.sleep(0.01)
    s.request_stop()
    loop.join(timeout=5)
    assert started == [
        "ingest_metadata",
        "ingest_prices",
        "price_alerts",
        "price_check",
        "tick",
    ]


def test_a_job_can_name_its_lane():
    config = SchedulerConfig(
        jobs=[
            JobConfig(
                name="t",
                action="tick",
                trigger=SessionTriggerConfig(offset_minutes=30),
                lane="general",
            )
        ]
    )
    [spec] = build_job_specs(config, env={})
    assert spec.lane == "general"


def test_run_pending_by_lane_runs_only_that_lane(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    specs = [_job("backup", "test_quick", 30), _job("tick", "test_quick", 45, lane="trading")]
    s = _sched(store, specs, clock)
    s.start()
    clock.advance(hours=1)
    assert [r.job_name for r in s.run_pending(lane="trading")] == ["tick"]
    assert [r.job_name for r in s.run_pending(lane="general")] == ["backup"]
    assert s.run_pending() == []


def test_a_long_maintenance_job_never_delays_the_tick(store):
    """The tick fires on time while a backup holds the general lane."""
    clock = FakeClock(_utc(2026, 9, 25, 20))
    specs = [
        _job("backup", "test_hang", 30),
        _job("tick", "test_quick", 45, lane="trading"),
    ]
    s = _sched(store, specs, clock, executor=LanesExecutor(), poll_seconds=0.05)
    s.start()
    clock.advance(minutes=35)  # the backup is due, the tick is not yet
    loop = threading.Thread(target=s.run_forever, daemon=True)
    loop.start()
    try:
        _wait_started("backup")
        clock.advance(minutes=15)
        _wait_started("tick")
        assert started == ["backup", "tick"]
        assert store.get("backup", "2026-09-25").status == "running"
        assert s.running is not None and "backup" in s.running
    finally:
        release.set()
        s.request_stop()
        loop.join(timeout=5)
    assert not loop.is_alive()
    assert store.get("tick", "2026-09-25").status == "succeeded"
    assert store.get("backup", "2026-09-25").status == "succeeded"


def test_the_local_backend_keeps_one_lane(store):
    """It writes the lake itself, so a tick waits for the backup there."""
    clock = FakeClock(_utc(2026, 9, 25, 20))
    specs = [_job("backup", "test_hang", 30), _job("tick", "test_quick", 45, lane="trading")]
    s = _sched(store, specs, clock, poll_seconds=0.05)
    s.start()
    clock.advance(hours=1)
    loop = threading.Thread(target=s.run_forever, daemon=True)
    loop.start()
    try:
        _wait_started("backup")
        time.sleep(0.5)
        assert started == ["backup"]
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while "tick" not in started and time.monotonic() < deadline:
        time.sleep(0.01)
    s.request_stop()
    loop.join(timeout=5)
    assert started == ["backup", "tick"]
