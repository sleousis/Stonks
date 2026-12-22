"""Dead-man pings and the deadline watchdog (roadmap 12.3). No HTTP."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import requests

from stonks.notify import Notification, Notifier
from stonks.scheduling.config import SchedulerConfig, alive_ping_url
from stonks.scheduling.deadman import (
    AlivePing,
    DeadlineWatchdog,
    HttpPinger,
    Pinger,
    alive_pings,
    missed_deadlines,
    ping_rid,
    ping_target,
)
from stonks.scheduling.jobs import JobSpec
from stonks.scheduling.runs import RunStore
from stonks.scheduling.scheduler import Scheduler
from stonks.scheduling.triggers import SessionTrigger

SECRET = "https://hc-ping.example/0f3c-secret-uuid"


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, n: Notification) -> None:
        self.sent.append(n)


class _Resp:
    def __init__(self, status=200):
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for url: {SECRET}")


class _Session:
    def __init__(self, resp=None, exc=None):
        self.calls = []
        self.resp, self.exc = resp or _Resp(), exc

    def post(self, url, params=None, data=None, timeout=None):
        self.calls.append((url, params, data, timeout))
        if self.exc:
            raise self.exc
        return self.resp


# ---- pinger ---------------------------------------------------------------------------


def test_ping_targets_follow_healthchecks_convention():
    assert ping_target("https://hc/x/", "start") == "https://hc/x/start"
    assert ping_target("https://hc/x", "success") == "https://hc/x"
    assert ping_target("https://hc/x", "fail") == "https://hc/x/fail"


def test_http_pinger_posts_with_run_id():
    session = _Session()
    run_id = "srun_0123456789abcdef0123456789abcdef"
    HttpPinger(timeout_seconds=3, session=session).ping(SECRET, "fail", run_id=run_id, body="boom")
    rid = "01234567-89ab-cdef-0123-456789abcdef"
    assert session.calls == [(f"{SECRET}/fail", {"rid": rid}, b"boom", 3)]


def test_every_run_id_reaches_the_monitor_as_a_uuid():
    """healthchecks.io answers 400 to a ``rid`` that is no UUID, and the
    ping is lost. The same run keeps the same one, so start and finish pair."""
    assert str(uuid.UUID(ping_rid("r1"))) == ping_rid("r1")
    assert ping_rid("r1") != ping_rid("r2")


def test_a_ping_without_a_run_sends_no_rid():
    session = _Session()
    HttpPinger(session=session).ping(SECRET, "success", run_id="")
    assert session.calls[0][1] == {}


# ---- the scheduler's own ping (REQ-OPS-HLT-10) ----------------------------------------


class _Pings(Pinger):
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def _send(self, url, event, *, run_id, body):
        self.sent.append((url, event))


def test_a_living_scheduler_pings_every_few_minutes():
    pings = _Pings()
    alive = AlivePing(SECRET, pings, every=timedelta(minutes=5))
    start = _utc(2026, 12, 14, 12, 0)
    for minute in range(11):
        alive.check(start + timedelta(minutes=minute))
    assert pings.sent == [(SECRET, "success")] * 3  # 12:00, 12:05, 12:10


def test_the_ping_url_comes_from_the_environment():
    config = SchedulerConfig()
    assert alive_ping_url(config, {}) is None
    assert alive_ping_url(config, {"HC_PING_SCHEDULER": "  "}) is None
    assert alive_ping_url(config, {"HC_PING_SCHEDULER": SECRET}) == SECRET
    own = SchedulerConfig(alive_ping_url=SECRET, alive_ping_url_env=None)
    assert alive_ping_url(own, {}) == SECRET
    assert SECRET not in repr(own)
    assert alive_pings(config, _Pings(), {}) == []
    assert len(alive_pings(config, _Pings(), {"HC_PING_SCHEDULER": SECRET})) == 1


def test_the_running_scheduler_pings_and_a_stopped_one_does_not(tmp_path):
    """The pings come from the thread that writes the heartbeat, so they end
    with the scheduler and the outside check notices."""
    store = RunStore(tmp_path / "s.sqlite")
    store.migrate()
    pings = _Pings()
    sent = threading.Event()

    class Alive(AlivePing):
        def check(self, now):
            super().check(now)
            sent.set()

    scheduler = Scheduler(
        [], store, settings=None, notifier=Recorder(), config=SchedulerConfig(watchdog_seconds=0.01)
    )
    dog = DeadlineWatchdog(
        [], store, Recorder(), extra_checks=[Alive(SECRET, pings, every=timedelta(0))]
    )
    thread = threading.Thread(target=scheduler.run_forever, kwargs={"watchdog": dog}, daemon=True)
    thread.start()
    assert sent.wait(20)
    scheduler.request_stop()
    thread.join(20)
    assert not thread.is_alive()
    count = len(pings.sent)
    assert count >= 1
    assert not threading.Event().wait(0.1)
    assert len(pings.sent) == count


@pytest.mark.parametrize(
    "session", [_Session(resp=_Resp(500)), _Session(exc=requests.ConnectionError(SECRET))]
)
def test_http_pinger_never_raises_or_logs_the_url(session, capsys):
    HttpPinger(session=session).ping(SECRET, "start", run_id="r1")
    out = capsys.readouterr().out
    assert "deadman.ping_failed" in out
    assert "secret-uuid" not in out


# ---- watchdog -------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path) -> RunStore:
    s = RunStore(tmp_path / "state.sqlite")
    s.migrate()
    s.register_instance("i1", host="h", pid=1, now=_utc(2026, 9, 25))
    return s


def _tick(deadline_minutes=60) -> JobSpec:
    return JobSpec(
        "tick",
        "tick",
        SessionTrigger("XNYS", offset=timedelta(minutes=45)),
        deadline=timedelta(minutes=deadline_minutes),
    )


def test_missing_run_after_deadline_alerts_once(store):
    notifier = Recorder()
    dog = DeadlineWatchdog([_tick()], store, notifier)
    # Friday 2026-09-25: fire 20:45 UTC, deadline 21:45.
    assert dog.check(_utc(2026, 9, 25, 21, 44)) == []
    [miss] = dog.check(_utc(2026, 9, 25, 21, 46))
    assert miss.reason == "did not run" and miss.fire.key == "2026-09-25"
    assert dog.check(_utc(2026, 9, 25, 22)) == []  # deduped
    assert len(notifier.sent) == 1
    assert "tick" in notifier.sent[0].title
    # a fresh watchdog (restart) doesn't re-alert either
    assert DeadlineWatchdog([_tick()], store, notifier).check(_utc(2026, 9, 26)) == []


def test_succeeded_or_skipped_run_is_on_time(store):
    spec = _tick()
    fire = spec.trigger.next_fire(_utc(2026, 9, 25))
    run_id = store.claim(spec, fire, instance_id="i1", now=fire.scheduled_for, catch_up=False)
    store.finish(run_id, "skipped", now=fire.scheduled_for)
    assert missed_deadlines([spec], store, _utc(2026, 9, 26)) == []


def test_running_or_failed_runs_are_reported(store):
    spec = _tick()
    fire = spec.trigger.next_fire(_utc(2026, 9, 25))
    run_id = store.claim(spec, fire, instance_id="i1", now=fire.scheduled_for, catch_up=False)
    [miss] = missed_deadlines([spec], store, _utc(2026, 9, 26))
    assert miss.reason == "still running"
    store.finish(run_id, "failed", now=fire.scheduled_for, error="x")
    [miss] = missed_deadlines([spec], store, _utc(2026, 9, 26))
    assert miss.reason == "failed"


def test_fires_before_first_start_are_ignored(store):
    assert missed_deadlines([_tick()], store, _utc(2026, 9, 26), not_before=_utc(2026, 9, 26)) == []
    # the watchdog reads not_before from the first registered instance
    late = RunStore(store._path)
    late.register_instance("i0", host="h", pid=1, now=_utc(2026, 8, 1))
    assert late.first_started_at() == _utc(2026, 8, 1)


def test_weekend_checks_fridays_run(store):
    [miss] = missed_deadlines([_tick()], store, _utc(2026, 9, 27, 12))  # Sunday
    assert miss.fire.key == "2026-09-25"


def test_jobs_without_deadline_are_not_watched(store):
    spec = JobSpec("h", "health", SessionTrigger("XNYS"))
    assert missed_deadlines([spec], store, _utc(2026, 9, 26)) == []


def test_extra_checks_run_with_each_check_and_a_failure_is_contained(store):
    seen = []

    class Boom:
        def check(self, now):
            raise RuntimeError("engine table locked")

    class Seen:
        def check(self, now):
            seen.append(now)

    dog = DeadlineWatchdog([], store, Recorder(), extra_checks=[Boom(), Seen()])
    now = _utc(2026, 9, 25, 15)
    assert dog.check(now) == []
    assert seen == [now]


def test_watchdog_includes_the_engine_deadman_from_settings(tmp_path):
    from stonks.config import Settings
    from stonks.engine.deadman import EngineDeadman, engine_deadman_from_settings

    settings = Settings()
    settings.state.path = tmp_path / "state.sqlite"
    store = RunStore(settings.state.path)
    store.migrate()
    dead = engine_deadman_from_settings(settings, store, Recorder())
    assert isinstance(dead, EngineDeadman)
    assert dead.minutes == settings.streaming.monitor.deadman_minutes


def test_a_newly_enabled_job_does_not_alert_for_fires_before_the_restart(tmp_path):
    """A job switched on (or added) and the scheduler restarted: fires
    before this start were never its to run, like the catch-up says, so
    they raise no alarm. Its first fire after the start is watched."""
    from stonks.scheduling.triggers import DailyTrigger

    store = RunStore(tmp_path / "state.sqlite")
    store.migrate()
    store.register_instance("old", host="h", pid=1, now=_utc(2026, 8, 1))
    store.register_instance("new", host="h", pid=2, now=_utc(2026, 9, 25, 10))
    backup = JobSpec(
        "backup",
        "backup",
        DailyTrigger(datetime.min.time().replace(hour=5)),
        deadline=timedelta(minutes=120),
    )
    notifier = Recorder()
    dog = DeadlineWatchdog([backup], store, notifier)
    assert dog.check(_utc(2026, 9, 25, 10, 1)) == []
    [miss] = dog.check(_utc(2026, 9, 26, 7, 1))
    assert miss.fire.key == "2026-09-26"
