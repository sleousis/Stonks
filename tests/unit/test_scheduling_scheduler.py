"""The scheduler loop (roadmap 12.2): claims, catch-up, coalescing, locks,
alerts and pings. Time is injected; nothing sleeps."""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.notify import Notification, Notifier
from stonks.scheduling.config import SchedulerConfig
from stonks.scheduling.deadman import Pinger
from stonks.scheduling.jobs import JobOutcome, JobSpec
from stonks.scheduling.local import register_action
from stonks.scheduling.runs import RunStore
from stonks.scheduling.scheduler import InstanceLock, Scheduler, SchedulerAlreadyRunningError
from stonks.scheduling.triggers import IntervalTrigger, SessionTrigger


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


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


class FakePinger(Pinger):
    def __init__(self) -> None:
        self.pings: list[tuple[str, str, str]] = []

    def _send(self, url, event, *, run_id, body):
        self.pings.append((url, event, run_id))


calls: list[tuple[str, date]] = []
behaviour: dict[str, object] = {}


@register_action("test_record")
def _record(ctx):
    calls.append((ctx.spec.name, ctx.fire.as_of))
    b = behaviour.get(ctx.spec.name)
    if isinstance(b, Exception):
        raise b
    if callable(b):
        return b(ctx)
    if isinstance(b, JobOutcome):
        return b
    return JobOutcome("succeeded", {"n": len(calls)})


@pytest.fixture(autouse=True)
def _reset():
    calls.clear()
    behaviour.clear()


@pytest.fixture
def store(tmp_path) -> RunStore:
    s = RunStore(tmp_path / "state.sqlite")
    s.migrate()
    return s


def _close_job(name="ingest", minutes=30, catch_up="latest", **kw) -> JobSpec:
    return JobSpec(
        name=name,
        action="test_record",
        trigger=SessionTrigger("XNYS", offset=timedelta(minutes=minutes)),
        catch_up=catch_up,
        **kw,
    )


def _sched(store, specs, clock, notifier=None, pinger=None, **cfg) -> Scheduler:
    return Scheduler(
        specs,
        store,
        settings=None,
        notifier=notifier or Recorder(),
        config=SchedulerConfig(**cfg),
        pinger=pinger,
        clock=clock,
    )


# ---- basic firing -------------------------------------------------------------------


def test_fires_after_close_once(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))  # Friday, before the close
    s = _sched(store, [_close_job()], clock, catch_up="none")
    s.start()
    assert s.run_pending() == []
    clock.advance(minutes=29)  # 20:29
    assert s.run_pending() == []
    clock.advance(minutes=2)  # 20:31
    [result] = s.run_pending()
    assert (result.status, result.fire.as_of, result.catch_up) == (
        "succeeded",
        date(2026, 9, 25),
        False,
    )
    clock.advance(minutes=5)
    assert s.run_pending() == []
    assert calls == [("ingest", date(2026, 9, 25))]
    run = store.get("ingest", "2026-09-25")
    assert run.status == "succeeded" and run.detail == {"n": 1}


def test_jobs_run_in_fire_order(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    specs = [_close_job("tick", 45), _close_job("ingest", 30)]
    s = _sched(store, specs, clock, catch_up="none")
    s.start()
    clock.advance(hours=1)
    assert [r.job_name for r in s.run_pending()] == ["ingest", "tick"]


def test_weekend_and_holiday_do_not_fire(store):
    clock = FakeClock(_utc(2026, 11, 26, 0))  # Thanksgiving
    s = _sched(store, [_close_job()], clock, catch_up="none")
    s.start()
    clock.advance(hours=23)
    assert s.run_pending() == []


# ---- catch-up -----------------------------------------------------------------------


def _seed_run(store, spec, fire_day: date, clock_time: datetime):
    fire = spec.trigger.last_fire_at_or_before(clock_time, timedelta(days=5))
    assert fire.as_of == fire_day
    run_id = store.claim(spec, fire, instance_id="old", now=clock_time, catch_up=False)
    store.finish(run_id, "succeeded", now=clock_time)


def test_catch_up_latest_runs_only_most_recent_missed(store):
    spec = _close_job()
    _seed_run(store, spec, date(2026, 9, 21), _utc(2026, 9, 21, 21))
    clock = FakeClock(_utc(2026, 9, 24, 12))  # Thursday morning; Tue+Wed missed
    s = _sched(store, [spec], clock)
    s.start()
    [r] = s.run_pending()
    assert (r.fire.as_of, r.catch_up) == (date(2026, 9, 23), True)
    assert store.get("ingest", "2026-09-22") is None
    assert s.run_pending() == []


def test_catch_up_all_is_capped_and_oldest_first(store):
    spec = _close_job(catch_up="all")
    _seed_run(store, spec, date(2026, 9, 21), _utc(2026, 9, 21, 21))
    clock = FakeClock(_utc(2026, 9, 25, 12))  # Tue, Wed, Thu missed
    s = _sched(store, [spec], clock, max_catch_up_runs=2)
    s.start()
    assert [r.fire.as_of for r in s.run_pending()] == [date(2026, 9, 23), date(2026, 9, 24)]


def test_first_start_has_nothing_to_catch_up(store):
    clock = FakeClock(_utc(2026, 9, 25, 12))
    s = _sched(store, [_close_job(catch_up="all")], clock)
    s.start()
    assert s.run_pending() == []


def test_catch_up_none(store):
    spec = _close_job(catch_up="none")
    _seed_run(store, spec, date(2026, 9, 21), _utc(2026, 9, 21, 21))
    clock = FakeClock(_utc(2026, 9, 25, 12))
    s = _sched(store, [spec], clock)
    s.start()
    assert s.run_pending() == []


def test_catch_up_window_limits_history(store):
    # Last ran long ago; only fires inside the window count.
    spec = _close_job(catch_up="all")
    _seed_run(store, spec, date(2026, 9, 14), _utc(2026, 9, 14, 21))
    clock = FakeClock(_utc(2026, 9, 25, 12))
    s = _sched(store, [spec], clock, catch_up_window_hours=36, max_catch_up_runs=10)
    s.start()
    assert [r.fire.as_of for r in s.run_pending()] == [date(2026, 9, 24)]


def test_catch_up_skips_fires_that_already_ran(store):
    spec = _close_job()
    _seed_run(store, spec, date(2026, 9, 24), _utc(2026, 9, 24, 21))
    clock = FakeClock(_utc(2026, 9, 25, 12))
    s = _sched(store, [spec], clock)
    s.start()
    assert s.run_pending() == []


def test_restart_does_not_rerun_a_finished_fire(store):
    spec = _close_job()
    clock = FakeClock(_utc(2026, 9, 25, 20))
    first = _sched(store, [spec], clock)
    first.start()
    clock.advance(hours=1)
    assert len(first.run_pending()) == 1
    second = _sched(store, [spec], clock)
    second.start()
    assert second.run_pending() == []
    assert len(calls) == 1


# ---- coalescing / double runs ------------------------------------------------------


def test_suspended_loop_coalesces_to_latest_fire(store):
    spec = JobSpec("health", "test_record", IntervalTrigger(timedelta(hours=1)), catch_up="none")
    clock = FakeClock(_utc(2026, 9, 25, 0, 30))
    s = _sched(store, [spec], clock)
    s.start()
    clock.advance(hours=5)  # machine slept through five fires
    [r] = s.run_pending()
    assert r.fire.scheduled_for == _utc(2026, 9, 25, 5)


def test_two_schedulers_never_run_the_same_fire(store):
    spec = _close_job()
    clock = FakeClock(_utc(2026, 9, 25, 20))
    a, b = _sched(store, [spec], clock), _sched(store, [spec], clock)
    a.start()
    b.start()
    clock.advance(hours=1)
    ra, rb = a.run_pending(), b.run_pending()
    assert [r.status for r in ra + rb] == ["succeeded", "already_claimed"]
    assert len(calls) == 1


def test_instance_lock_is_exclusive(tmp_path):
    path = tmp_path / "scheduler.lock"
    with InstanceLock(path), pytest.raises(SchedulerAlreadyRunningError):
        InstanceLock(path).acquire()
    # released: a new scheduler can take it
    lock = InstanceLock(path)
    lock.acquire()
    lock.release()


def _cut_off(store, spec, at) -> str:
    """A run its process never finished."""
    fire = spec.trigger.next_fire(_utc(2026, 9, 25))
    run_id = store.claim(spec, fire, instance_id="crashed", now=at, catch_up=False)
    assert run_id is not None
    return run_id


def test_a_run_cut_off_by_a_restart_starts_again_when_it_may_repeat(store):
    spec = _close_job(repeat_interrupted=True)
    run_id = _cut_off(store, spec, _utc(2026, 9, 25, 20, 31))
    notifier = Recorder()
    s = _sched(store, [spec], FakeClock(_utc(2026, 9, 25, 20, 40)), notifier)
    s.start()
    [r] = s.run_pending()
    assert (r.status, r.run_id) == ("succeeded", run_id)
    run = store.get("ingest", "2026-09-25")
    assert run.status == "succeeded" and run.error is None
    assert calls == [("ingest", date(2026, 9, 25))] and notifier.sent == []
    assert s.run_pending() == []


def test_a_repeat_goes_on_from_what_the_run_had_kept(store):
    spec = _close_job(repeat_interrupted=True, retries=3)
    store.keep(_cut_off(store, spec, _utc(2026, 9, 25, 20, 31)), {"job_id": "job_9"})
    seen = []
    behaviour["ingest"] = lambda ctx: seen.append(dict(ctx.resume)) or JobOutcome("succeeded")
    s = _sched(store, [spec], FakeClock(_utc(2026, 9, 25, 20, 40)))
    s.start()
    s.run_pending()
    assert seen == [{"job_id": "job_9"}]
    assert store.get("ingest", "2026-09-25").detail["attempts"] == 2  # the cut off try counts


@pytest.mark.parametrize(("retries", "starts"), [(0, 1), (2, 2)])
def test_a_run_that_takes_the_process_down_is_given_up_and_reported(store, retries, starts):
    spec = _close_job(repeat_interrupted=True, retries=retries)
    _cut_off(store, spec, _utc(2026, 9, 25, 20, 31))
    clock, notifier = FakeClock(_utc(2026, 9, 25, 20, 40)), Recorder()

    class Crash(BaseException):
        pass

    def crash(ctx):
        raise Crash

    behaviour["ingest"] = crash
    for _ in range(starts):
        s = _sched(store, [spec], clock, notifier)
        s.start()
        assert notifier.sent == []
        with pytest.raises(Crash):
            s.run_pending()
    last = _sched(store, [spec], clock, notifier)
    last.start()
    assert last.run_pending() == [] and len(calls) == starts
    [sent] = notifier.sent
    assert "did not finish" in sent.message


def test_a_cut_off_run_of_long_ago_is_reported_not_repeated(store):
    spec = _close_job(repeat_interrupted=True)
    _cut_off(store, spec, _utc(2026, 9, 25, 20, 31))
    notifier = Recorder()
    s = _sched(store, [spec], FakeClock(_utc(2026, 10, 1, 9)), notifier)
    s.start()
    [r] = s.run_pending()  # the newest missed fire only
    assert r.fire.key == "2026-09-30"
    assert [n.fields["run_key"] for n in notifier.sent] == ["2026-09-25"]


def test_a_cut_off_run_that_comes_round_soon_is_not_reported(store):
    spec = JobSpec("ingest", "test_record", IntervalTrigger(timedelta(minutes=5)))
    fire = spec.trigger.next_fire(_utc(2026, 9, 25, 20, 31))
    store.claim(spec, fire, instance_id="crashed", now=fire.scheduled_for, catch_up=False)
    notifier = Recorder()
    _sched(store, [spec], FakeClock(_utc(2026, 9, 25, 20, 40)), notifier).start()
    assert notifier.sent == []
    assert store.get("ingest", fire.key).status == "failed"


def test_which_jobs_start_again_after_a_crash():
    from stonks.scheduling.jobs import build_job_specs

    again = {s.name for s in build_job_specs(SchedulerConfig()) if s.repeat_interrupted}
    assert {"ingest_prices", "tick", "price_alerts", "screen_alerts", "price_check"} <= again
    never = {"live_submit", "live_stops", "algo_slices", "options_live", "engine_start", "plans"}
    assert not again & never


@pytest.mark.parametrize(("minutes", "status"), [(10, "succeeded"), (200, "skipped")])
def test_a_run_the_pc_slept_through_is_skipped_when_it_comes_too_late(store, minutes, status):
    """A PC that sleeps over the open must not start the engine at midday."""
    spec = JobSpec(
        "ingest",
        "test_record",
        SessionTrigger("XNYS", "open", timedelta(minutes=-15)),
        catch_up="none",
        late_grace=timedelta(minutes=15),
    )
    clock = FakeClock(_utc(2026, 9, 25, 13, 10))  # the open is at 13:30
    s = _sched(store, [spec], clock)
    s.start()
    clock.advance(minutes=5 + minutes)
    [r] = s.run_pending()
    assert r.status == status and len(calls) == (status == "succeeded")
    if status == "skipped":
        run = store.get("ingest", "2026-09-25")
        assert run.detail == {"reason": "missed_window", "late_minutes": 200}
    assert s.run_pending() == []


def test_the_engine_never_starts_late_and_a_late_stop_order_run_still_counts():
    from stonks.scheduling.jobs import build_job_specs

    specs = {s.name: s for s in build_job_specs(SchedulerConfig())}
    for name in ("engine_start", "briefing_pre_open"):
        assert specs[name].late_grace == -specs[name].trigger.offset  # until the open
    assert specs["live_stops"].late_grace is None


def test_start_marks_interrupted_runs_failed(store):
    notifier = Recorder()
    spec = _close_job()
    fire = spec.trigger.next_fire(_utc(2026, 9, 25))
    store.claim(spec, fire, instance_id="crashed", now=_utc(2026, 9, 25, 21), catch_up=False)
    s = _sched(store, [spec], FakeClock(_utc(2026, 9, 25, 22)), notifier)
    s.start()
    [sent] = notifier.sent
    assert sent.title == "scheduled job ingest failed" and "did not finish" in sent.message
    run = store.get("ingest", fire.key)
    assert run.status == "failed" and "interrupted" in run.error
    # the interrupted fire has a row, so catch-up doesn't blindly rerun it
    assert s.run_pending() == []


# ---- failures, alerts, pings --------------------------------------------------------


def test_exception_fails_the_run_and_alerts(store):
    notifier, pinger = Recorder(), FakePinger()
    spec = _close_job(ping_url="https://hc.example/abc")
    behaviour["ingest"] = RuntimeError("vendor down")
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [spec], clock, notifier=notifier, pinger=pinger)
    s.start()
    clock.advance(hours=1)
    [r] = s.run_pending()
    assert r.status == "failed"
    assert store.get("ingest", "2026-09-25").error == "RuntimeError: vendor down"
    [alert] = notifier.sent
    assert alert.level == "error" and "ingest" in alert.title
    assert [p[1] for p in pinger.pings] == ["start", "fail"]
    assert pinger.pings[0][2] == pinger.pings[1][2] == r.run_id


def test_action_that_alerted_itself_is_not_alerted_twice(store):
    notifier = Recorder()
    behaviour["ingest"] = JobOutcome("failed", {"error": "tick error"}, alerted=True)
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_close_job()], clock, notifier=notifier)
    s.start()
    clock.advance(hours=1)
    assert s.run_pending()[0].status == "failed"
    assert notifier.sent == []


def test_success_and_skip_ping_success(store):
    pinger = FakePinger()
    behaviour["ingest"] = JobOutcome("skipped", {"reason": "market_closed"})
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_close_job(ping_url="https://hc.example/abc")], clock, pinger=pinger)
    s.start()
    clock.advance(hours=1)
    assert s.run_pending()[0].status == "skipped"
    assert [p[1] for p in pinger.pings] == ["start", "success"]


# ---- shutdown and the loop --------------------------------------------------------


def test_stop_request_finishes_current_job_then_stops(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    specs = [_close_job("ingest", 30), _close_job("tick", 45)]
    s = _sched(store, specs, clock)

    def stop_during(ctx):
        s.request_stop()
        return JobOutcome("succeeded")

    behaviour["ingest"] = stop_during
    s.start()
    clock.advance(hours=1)
    assert [r.job_name for r in s.run_pending()] == ["ingest"]
    assert store.get("tick", "2026-09-25") is None


def test_run_forever_with_injected_wait(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_close_job()], clock, poll_seconds=3600)
    waits: list[float] = []

    def fake_wait(seconds: float) -> None:
        waits.append(seconds)
        clock.advance(seconds=seconds)
        if len(waits) >= 3:
            s.request_stop()

    s.run_forever(wait=fake_wait)
    # first wake lands exactly on the 20:30 fire, then polls
    assert waits[:2] == [1800, 3600]
    assert calls == [("ingest", date(2026, 9, 25))]
    inst = store.latest_instance()
    assert inst["id"] == s.instance_id and inst["stopped_at"] is not None


def test_request_stop_from_another_thread_wakes_the_loop(store):
    clock = FakeClock(_utc(2026, 9, 26, 12))  # Saturday: nothing due
    s = _sched(store, [_close_job()], clock, poll_seconds=3600)
    t = threading.Thread(target=s.run_forever)
    t.start()
    s.request_stop()
    t.join(timeout=5)
    assert not t.is_alive()


def test_next_runs(store):
    clock = FakeClock(_utc(2026, 9, 25, 22))
    s = _sched(store, [_close_job()], clock)
    [n] = s.next_runs()
    assert n.next_fire.scheduled_for == _utc(2026, 9, 28, 20, 30)
    assert "XNYS" in n.trigger


def test_heartbeat_and_watchdog_run_while_a_long_job_blocks_the_loop(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_close_job()], clock, watchdog_seconds=0.01)
    checked = threading.Event()

    class Dog:
        def check(self, now):
            checked.set()
            return []

    def long_job(ctx):
        assert checked.wait(5), "watchdog never ran while the job was running"
        s.request_stop()
        return JobOutcome("succeeded")

    behaviour["ingest"] = long_job
    s.run_forever(wait=lambda seconds: clock.advance(hours=1), watchdog=Dog())
    assert store.get("ingest", "2026-09-25").status == "succeeded"


# ---- self-review regressions -------------------------------------------------------


def test_manual_run_does_not_hide_a_missed_fire_from_catch_up(store):
    from stonks.scheduling.triggers import Fire

    spec = _close_job()
    _seed_run(store, spec, date(2026, 9, 22), _utc(2026, 9, 22, 21))
    # Thursday 09:00: a manual run for another day; Wednesday's fire was missed.
    manual = Fire(_utc(2026, 9, 24, 9), date(2026, 9, 21), "manual:2026-09-24T09:00:00+00:00")
    run_id = store.claim(spec, manual, instance_id="cli", now=manual.scheduled_for, catch_up=False)
    store.finish(run_id, "succeeded", now=manual.scheduled_for)
    s = _sched(store, [spec], FakeClock(_utc(2026, 9, 24, 12)))
    s.start()
    assert [r.fire.as_of for r in s.run_pending()] == [date(2026, 9, 23)]


def test_recovery_leaves_a_fresh_manual_run_alone(store):
    from stonks.scheduling.triggers import Fire

    spec = _close_job()
    now = _utc(2026, 9, 25, 12)
    manual = Fire(now, date(2026, 9, 25), f"manual:{now.isoformat()}")
    store.claim(spec, manual, instance_id="cli", now=now, catch_up=False)
    _sched(store, [spec], FakeClock(now + timedelta(minutes=5))).start()
    assert store.get("ingest", manual.key).status == "running"
    _sched(store, [spec], FakeClock(now + timedelta(days=2))).start()
    assert store.get("ingest", manual.key).status == "failed"


def test_a_store_error_mid_batch_is_retried_not_lost(store, monkeypatch):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_close_job("ingest", 30), _close_job("tick", 45)], clock)
    s.start()
    clock.advance(hours=1)
    real_claim = store.claim
    failures = iter([True])

    def flaky(spec, fire, **kw):
        if spec.name == "tick" and next(failures, False):
            raise RuntimeError("database is locked")
        return real_claim(spec, fire, **kw)

    monkeypatch.setattr(store, "claim", flaky)
    with pytest.raises(RuntimeError):
        s.run_pending()
    assert store.get("ingest", "2026-09-25").status == "succeeded"
    clock.advance(minutes=1)
    assert [r.job_name for r in s.run_pending()] == ["tick"]


def test_loop_survives_a_failing_iteration(store, monkeypatch):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_close_job()], clock, poll_seconds=3600)
    boom = iter([True])

    real = s.run_pending

    def flaky(*lane):
        if next(boom, False):
            raise RuntimeError("database is locked")
        return real(*lane)

    monkeypatch.setattr(s, "run_pending", flaky)
    waits = []

    def fake_wait(seconds):
        waits.append(seconds)
        clock.advance(seconds=seconds)
        if len(waits) >= 2:
            s.request_stop()

    s.run_forever(wait=fake_wait)
    assert calls == [("ingest", date(2026, 9, 25))]


def test_a_held_scheduler_starts_nothing_and_runs_the_due_fire_after_release(store):
    """Prepare for restart: due fires stay due while held (auto deploy 12)."""
    clock = FakeClock(_utc(2026, 9, 25, 20))  # Friday, before the close
    s = _sched(store, [_close_job()], clock, catch_up="none")
    s.start()
    s.hold()
    assert s.held
    clock.advance(minutes=31)  # due now, but held
    assert s.run_pending() == []
    assert calls == []
    s.release()
    [result] = s.run_pending()
    assert result.status == "succeeded"
    assert calls == [("ingest", date(2026, 9, 25))]


# ---- retries (REQ-OPS-SCHED-18, Owner OPS4) -------------------------------------------


def _retry_sched(store, spec, clock, notifier, waits, **cfg):
    def sleep(seconds: float) -> bool:
        waits.append(seconds)
        clock.advance(seconds=seconds)
        return False  # not stopped

    s = Scheduler(
        [spec],
        store,
        settings=None,
        notifier=notifier,
        config=SchedulerConfig(**cfg),
        clock=clock,
        sleep=sleep,
    )
    s.start()
    return s


def test_a_retrying_job_that_recovers_succeeds_without_an_alert(store):
    notifier, waits = Recorder(), []
    tries = iter([RuntimeError("vendor 503"), RuntimeError("vendor 503")])

    def flaky(ctx):
        exc = next(tries, None)
        if exc is not None:
            raise exc
        return JobOutcome("succeeded", {"rows": 5})

    behaviour["ingest"] = flaky
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _retry_sched(store, _close_job(retries=3), clock, notifier, waits)
    clock.advance(hours=1)
    [r] = s.run_pending()
    assert r.status == "succeeded"
    assert len(calls) == 3
    assert waits == [30.0, 120.0]  # the default backoff
    assert notifier.sent == []
    run = store.get("ingest", "2026-09-25")
    assert run.status == "succeeded" and run.detail["attempts"] == 3


def test_a_recovered_run_is_logged_not_alerted(store, monkeypatch):
    """REQ-OPS-HLT-13: a retry that passed is a log line, never an alert."""
    import structlog
    from structlog.testing import capture_logs

    from stonks.scheduling import scheduler as scheduler_module

    notifier, waits = Recorder(), []
    tries = iter([RuntimeError("vendor 503")])

    def flaky(ctx):
        exc = next(tries, None)
        if exc is not None:
            raise exc
        return JobOutcome("succeeded", {})

    behaviour["ingest"] = flaky
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _retry_sched(store, _close_job(retries=3), clock, notifier, waits)
    clock.advance(hours=1)
    with capture_logs() as logs:
        # a fresh logger reads the capture (structlog caches on first use)
        monkeypatch.setattr(
            scheduler_module, "_log", structlog.get_logger(scheduler_module.__name__)
        )
        [r] = s.run_pending()
    assert r.status == "succeeded"
    assert notifier.sent == []
    recovered = [e for e in logs if e["event"] == "scheduler.run_recovered"]
    assert len(recovered) == 1 and recovered[0]["attempts"] == 2


def test_a_retrying_job_alerts_once_after_its_last_try(store):
    notifier, waits = Recorder(), []
    behaviour["ingest"] = RuntimeError("vendor down")
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _retry_sched(store, _close_job(retries=3), clock, notifier, waits)
    clock.advance(hours=1)
    [r] = s.run_pending()
    assert r.status == "failed"
    assert len(calls) == 4  # the first try and 3 retries
    assert waits == [30.0, 120.0, 300.0]
    [alert] = notifier.sent
    assert "ingest" in alert.title and "4 tries" in alert.message
    assert store.get("ingest", "2026-09-25").detail["attempts"] == 4


def test_a_failed_outcome_is_retried_too(store):
    notifier, waits = Recorder(), []
    outcomes = iter([JobOutcome("failed", {"error": "3 tickers failed"})])
    behaviour["ingest"] = lambda ctx: next(outcomes, JobOutcome("succeeded"))
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _retry_sched(store, _close_job(retries=3), clock, notifier, waits)
    clock.advance(hours=1)
    assert s.run_pending()[0].status == "succeeded"
    assert len(calls) == 2 and notifier.sent == []


def test_an_action_that_alerted_itself_is_not_retried(store):
    notifier, waits = Recorder(), []
    behaviour["ingest"] = JobOutcome("failed", {"error": "quarantine"}, alerted=True)
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _retry_sched(store, _close_job(retries=3), clock, notifier, waits)
    clock.advance(hours=1)
    assert s.run_pending()[0].status == "failed"
    assert len(calls) == 1 and waits == [] and notifier.sent == []


def test_retries_stop_when_the_deadline_cannot_be_met(store):
    notifier, waits = Recorder(), []
    behaviour["ingest"] = RuntimeError("vendor down")
    clock = FakeClock(_utc(2026, 9, 25, 20))
    # Fire 20:30, deadline 20:35: started at 20:33, a 30 s wait plus a try
    # still fits; then the 120 s wait would end past the deadline.
    spec = _close_job(retries=3, deadline=timedelta(minutes=5))
    s = _retry_sched(store, spec, clock, notifier, waits)
    clock.advance(minutes=33)
    [r] = s.run_pending()
    assert r.status == "failed"
    assert waits == [30.0]
    assert len(calls) == 2
    [alert] = notifier.sent
    assert "deadline" in alert.message


def test_a_stop_during_the_backoff_ends_the_retries(store):
    notifier = Recorder()
    behaviour["ingest"] = RuntimeError("vendor down")
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = Scheduler(
        [_close_job(retries=3)],
        store,
        settings=None,
        notifier=notifier,
        clock=clock,
        sleep=lambda seconds: True,  # the stop event was set while waiting
    )
    s.start()
    clock.advance(hours=1)
    assert s.run_pending()[0].status == "failed"
    assert len(calls) == 1
    assert len(notifier.sent) == 1


def test_jobs_without_retries_run_once(store):
    notifier, waits = Recorder(), []
    behaviour["ingest"] = RuntimeError("vendor down")
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _retry_sched(store, _close_job(), clock, notifier, waits)
    clock.advance(hours=1)
    assert s.run_pending()[0].status == "failed"
    assert len(calls) == 1 and waits == []


def test_the_backoff_is_configurable(store):
    notifier, waits = Recorder(), []
    behaviour["ingest"] = RuntimeError("vendor down")
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _retry_sched(
        store, _close_job(retries=3), clock, notifier, waits, retry_backoff_seconds=[5, 10]
    )
    clock.advance(hours=1)
    s.run_pending()
    assert waits == [5.0, 10.0, 10.0]  # the last step repeats


OUTAGE = {"outage": True, "error": "The data provider is not answering"}


def test_a_provider_that_is_down_is_asked_again_until_the_deadline(store):
    """The usual three retries cover minutes, an outage lasts longer."""
    notifier, waits = Recorder(), []
    tries = iter([OUTAGE] * 7)

    def ingest(ctx):
        detail = next(tries, None)
        return JobOutcome("failed", detail) if detail else JobOutcome("succeeded")

    behaviour["ingest"] = ingest
    clock = FakeClock(_utc(2026, 9, 25, 20))
    spec = _close_job(retries=3, retry_outages=True, deadline=timedelta(minutes=60))
    s = _retry_sched(store, spec, clock, notifier, waits)
    clock.advance(minutes=30)
    assert s.run_pending()[0].status == "succeeded"
    assert waits == [30.0, 120.0, 300.0, 300.0, 300.0, 300.0, 300.0]
    assert notifier.sent == []


@pytest.mark.parametrize(
    ("spec", "tries"),
    [
        ({"retry_outages": True, "deadline": timedelta(minutes=60)}, 14),  # until 21:30
        ({"retry_outages": True}, 4),  # no deadline to stop at
        ({"deadline": timedelta(minutes=60)}, 4),
    ],
)
def test_an_outage_that_does_not_end_alerts_once(store, spec, tries):
    notifier, waits = Recorder(), []
    behaviour["ingest"] = JobOutcome("failed", OUTAGE)
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _retry_sched(store, _close_job(retries=3, **spec), clock, notifier, waits)
    clock.advance(minutes=30)
    assert s.run_pending()[0].status == "failed"
    assert len(calls) == tries
    [alert] = notifier.sent
    assert "not answering" in alert.message


def test_the_price_update_waits_for_an_outage_to_end():
    from stonks.scheduling.jobs import build_job_specs

    jobs = {s.name: s for s in build_job_specs(SchedulerConfig(), env={})}
    assert [n for n, s in jobs.items() if s.retry_outages] == ["ingest_prices"]
    assert jobs["ingest_prices"].deadline is not None


# ---- a restart while a run only waits (REQ-OPS-CD-68) -----------------------------------


def test_a_hold_ends_the_wait_before_a_retry_and_the_run_goes_on_after_release(store):
    notifier = Recorder()
    outcomes = iter([JobOutcome("failed", {"error": "vendor down"})])
    first = threading.Event()

    def flaky(ctx):
        first.set()
        return next(outcomes, JobOutcome("succeeded", {"rows": 5}))

    behaviour["ingest"] = flaky
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_close_job(retries=3)], clock, notifier)  # really waits 30 s
    s.start()
    clock.advance(hours=1)
    thread = threading.Thread(target=s.run_pending, daemon=True)
    thread.start()
    assert first.wait(10)
    s.hold()
    thread.join(10)
    assert not thread.is_alive() and s.running is None
    run = store.get("ingest", "2026-09-25")
    assert run.status == "skipped" and run.detail["reason"] == "paused_for_restart"
    assert [d.spec.name for d in s.paused] == ["ingest"]
    assert s.run_pending() == []  # still held
    s.release()
    [r] = s.run_pending()
    assert r.status == "succeeded" and r.run_id == run.id
    assert store.get("ingest", "2026-09-25").detail["attempts"] == 2  # the tries go on
    assert len(calls) == 2 and notifier.sent == []
    assert s.paused == [] and s.run_pending() == []


def _paused_store(store, clock, **kw) -> JobSpec:
    """A run that gave way, then a stopped scheduler."""
    spec = _close_job(retries=3, **kw)
    behaviour["ingest"] = JobOutcome("failed", {"error": "vendor down"})
    s = _sched(store, [spec], clock)
    s.start()
    clock.advance(hours=1)

    def fail_and_hold(ctx):
        s.hold()
        return JobOutcome("failed", {"error": "vendor down"})

    behaviour["ingest"] = fail_and_hold
    s.run_pending()
    s.stop()
    calls.clear()
    behaviour["ingest"] = JobOutcome("succeeded")
    return spec


@pytest.mark.parametrize("catch_up", ["latest", "none"])
def test_a_paused_run_starts_again_once_after_a_restart(store, catch_up):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    spec = _paused_store(store, clock, catch_up=catch_up)
    two = [_sched(store, [spec], clock) for _ in range(2)]
    for s in two:
        s.start()
    assert [r.status for s in two for r in s.run_pending()] == ["succeeded", "already_claimed"]
    assert calls == [("ingest", date(2026, 9, 25))]
    third = _sched(store, [spec], clock)
    third.start()
    assert third.run_pending() == []


def test_a_run_paused_long_ago_stays_as_it_is(store):
    clock = FakeClock(_utc(2026, 9, 25, 20))
    spec = _paused_store(store, clock, catch_up="none")
    clock.advance(hours=73)  # past [scheduler] catch_up_window_hours
    s = _sched(store, [spec], clock)
    s.start()
    assert s.run_pending() == []


def test_a_run_at_work_is_never_paused(store):
    started, release = threading.Event(), threading.Event()

    def work(ctx):
        started.set()
        assert release.wait(10)
        return JobOutcome("succeeded")

    behaviour["ingest"] = work
    clock = FakeClock(_utc(2026, 9, 25, 20))
    s = _sched(store, [_close_job(retries=3)], clock)
    s.start()
    clock.advance(hours=1)
    thread = threading.Thread(target=s.run_pending, daemon=True)
    thread.start()
    assert started.wait(10)
    s.hold()
    assert s.running == "ingest" and s.paused == []
    release.set()
    thread.join(10)
    assert store.get("ingest", "2026-09-25").status == "succeeded" and s.paused == []
