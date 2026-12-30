"""A drain never waits for a scheduled run that waits for the drain
(REQ-OPS-CD-68). Live on 2026-12-30 ``universes_refresh`` queued a job, the
drain held it, the run waited for it and the drain waited for the run."""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from stonks.accounts import Scope
from stonks.app.context import AppContext
from stonks.app.drain import wait_until
from stonks.app.schedule import RunNowRequest
from stonks.app.services import Services
from stonks.app.universes import UNIVERSE_ENSURE_JOB, UNIVERSE_REFRESH_JOB
from stonks.autodeploy.contract import DrainRequest
from stonks.scheduling.config import SchedulerConfig
from stonks.scheduling.in_process import InProcessExecutor
from stonks.scheduling.jobs import JobSpec
from stonks.scheduling.runs import RunStore
from stonks.scheduling.scheduler import Scheduler
from stonks.scheduling.triggers import Fire, SessionTrigger
from stonks.store.lake import DuckDBLake
from stonks.universes import UniverseDefinition, UniverseStore
from tests.fixtures.universes import FakeListingSource, bars
from tests.integration.app.test_drain import _crash_records, _drained, _exit_and_restart
from tests.integration.app.test_scheduling_backends import Recorder

WAIT = 30.0
AS_OF = date(2026, 4, 1)
JOB = "universes_refresh"

pytestmark = pytest.mark.usefixtures("no_trading_due")


def _source() -> FakeListingSource:
    return FakeListingSource(prices={"NEW.US": bars("NEW.US", date(2026, 3, 2), AS_OF)})


def _services(settings, source) -> Services:
    svc = Services.create(AppContext(settings, source_factory=lambda: source))
    svc.start()
    return svc


def _hosted(svc: Services, settings, notifier=None) -> Scheduler:
    """A hosted scheduler with the one job, whose loop the test drives."""
    store = RunStore(settings.state.path)
    store.migrate()
    scheduler = Scheduler(
        [
            JobSpec(
                JOB,
                JOB,
                SessionTrigger("XNYS", offset=timedelta(minutes=30)),
                params={"ensure_days": 10},
                retries=3,
                catch_up="none",
            )
        ],
        store,
        settings=settings,
        notifier=notifier or Recorder(),
        config=SchedulerConfig(),
        executor=InProcessExecutor(svc),
    )
    scheduler.start()
    svc.schedule.handle = SimpleNamespace(scheduler=scheduler)  # type: ignore[assignment]
    return scheduler


def _stop(svc: Services) -> None:
    svc.schedule.handle = None
    svc.shutdown(wait=True)


def _fire() -> Fire:
    return Fire(datetime(2026, 4, 1, 21, tzinfo=UTC), AS_OF, AS_OF.isoformat())


def _start_run(scheduler: Scheduler) -> threading.Thread:
    thread = threading.Thread(
        target=scheduler.run_one, args=(scheduler.specs[0], _fire()), daemon=True
    )
    thread.start()
    return thread


def _save(settings, *ids: str) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        for uid in ids:
            UniverseStore(lake).save(
                UniverseDefinition(id=uid, kind="list", spec={"tickers": ["UP.US", "NEW.US"]})
            )


def _busy_lane(svc: Services) -> threading.Event:
    """Keep ``lake_write`` busy with work a drain waits for."""
    release, started = threading.Event(), threading.Event()

    def work(params, ctx):
        started.set()
        assert release.wait(WAIT)
        return {}

    svc.runner.register("test_busy", work, lock="lake_write", restart="wait")
    svc.runner.submit("test_busy", {})
    assert started.wait(WAIT)
    return release


def _drain(svc: Services) -> None:
    svc.drain.start(
        DrainRequest(origin="deploy", reason="test", deadline_s=600, expiry_s=600), actor="test"
    )


def _succeeded(svc: Services, kind: str) -> list[str]:
    with svc.context.state() as state:
        rows = state.sql(
            "SELECT json_extract(params_json, '$.universe_id') AS uid FROM jobs"
            " WHERE kind = ? AND status = 'succeeded' ORDER BY uid",
            [kind],
        )
    return [r["uid"] for r in rows]


def test_a_run_waiting_for_a_held_job_gives_way_and_goes_on_after_the_restart(settings, seeded):
    source = _source()
    _save(settings, "one", "two", "three")
    svc = _services(settings, source)
    scheduler = _hosted(svc, settings)
    at_second, go_on = threading.Event(), threading.Event()
    submit = svc.universes.submit_refresh

    def second_waits(universe_id, *args, **kw):
        if _succeeded(svc, UNIVERSE_ENSURE_JOB):  # one universe is done
            at_second.set()
            assert go_on.wait(WAIT)
        return submit(universe_id, *args, **kw)

    svc.universes.submit_refresh = second_waits  # type: ignore[method-assign]
    thread = _start_run(scheduler)
    assert at_second.wait(WAIT)
    _drain(svc)
    assert not _drained(svc)  # the run is at work: waited for
    go_on.set()
    assert wait_until(lambda: _drained(svc), WAIT), svc.drain.status()
    thread.join(WAIT)
    status = svc.drain.status()
    assert status is not None
    assert [(i.label, i.state) for i in status.items if i.participant == "scheduler"] == [
        (f"scheduled job {JOB}", "parked")
    ]
    run = RunStore(settings.state.path).get(JOB, AS_OF.isoformat())
    assert run is not None and run.status == "skipped"
    first = list(run.detail["resume"]["universes"])  # type: ignore[index]
    assert len(first) == 1

    svc.schedule.handle = None
    fresh = _exit_and_restart(svc, settings, source)
    try:
        assert _succeeded(fresh, UNIVERSE_REFRESH_JOB) == first  # nothing held was left to run
        notifier = Recorder()
        again = _hosted(fresh, settings, notifier)
        [result] = again.run_pending()
        assert result.status == "succeeded", result.detail
        assert set(result.detail["universes"]) == {"one", "two", "three"}
        assert again.run_pending() == []
        # each universe once: the first was not done over
        assert _succeeded(fresh, UNIVERSE_REFRESH_JOB) == ["one", "three", "two"]
        assert _succeeded(fresh, UNIVERSE_ENSURE_JOB) == ["one", "three", "two"]
        assert len(RunStore(settings.state.path).recent()) == 1
        assert notifier.sent == []
    finally:
        _stop(fresh)
    assert _crash_records(settings) == 0


def test_a_run_behind_other_lake_work_goes_on_when_the_drain_is_lifted(settings, seeded):
    """Its job was queued before the drain, as on 2026-12-30."""
    _save(settings, "one", "two")
    svc = _services(settings, _source())
    scheduler = _hosted(svc, settings)
    release = _busy_lane(svc)
    try:
        thread = _start_run(scheduler)
        assert wait_until(lambda: bool(svc.runner.store.pending((UNIVERSE_REFRESH_JOB,))), WAIT)
        _drain(svc)
        assert not _drained(svc)
        release.set()
        thread.join(WAIT)
        assert not thread.is_alive()
        assert wait_until(lambda: _drained(svc), WAIT)
        assert scheduler.run_pending() == []  # held
        svc.drain.cancel("test")
        [result] = scheduler.run_pending()
        assert result.status == "succeeded", result.detail
        assert _succeeded(svc, UNIVERSE_REFRESH_JOB) == ["one", "two"]
    finally:
        release.set()
        _stop(svc)


def test_a_run_whose_fetch_parked_waits_for_that_fetch_after_the_restart(settings, seeded):
    source = _source()
    _save(settings, "one", "two")
    svc = _services(settings, source)
    scheduler = _hosted(svc, settings)
    refreshed, go_on = threading.Event(), threading.Event()
    submit = svc.universes.submit_ensure

    def busy_first(universe_id, *args, **kw):
        # other lake work is in front, so the fetch is queued when we drain
        release = _busy_lane(svc)
        job = submit(universe_id, *args, **kw)
        refreshed.set()
        assert go_on.wait(WAIT)
        release.set()
        return job

    svc.universes.submit_ensure = busy_first  # type: ignore[method-assign]
    thread = _start_run(scheduler)
    assert refreshed.wait(WAIT)
    _drain(svc)
    go_on.set()
    assert wait_until(lambda: _drained(svc), WAIT), svc.drain.status()
    thread.join(WAIT)
    svc.schedule.handle = None
    fresh = _exit_and_restart(svc, settings, source)
    try:
        [result] = _hosted(fresh, settings).run_pending()
        assert result.status == "succeeded", result.detail
        assert _succeeded(fresh, UNIVERSE_REFRESH_JOB) == ["one", "two"]
        assert _succeeded(fresh, UNIVERSE_ENSURE_JOB) == ["one", "two"]
    finally:
        _stop(fresh)


def test_a_run_now_gives_way_too_and_the_hosted_scheduler_goes_on(settings, seeded):
    _save(settings, "one")
    svc = _services(settings, _source())
    scheduler = _hosted(svc, settings)
    release = _busy_lane(svc)
    try:
        svc.schedule.run_now(Scope.service("test"), JOB, RunNowRequest(as_of=AS_OF, reason="test"))
        assert wait_until(lambda: bool(svc.runner.store.pending((UNIVERSE_REFRESH_JOB,))), WAIT)
        _drain(svc)
        release.set()
        assert wait_until(lambda: _drained(svc), WAIT), svc.drain.status()
        assert wait_until(lambda: [d.spec.name for d in scheduler.paused] == [JOB], WAIT)
        svc.drain.cancel("test")
        [result] = scheduler.run_pending()
        assert result.status == "succeeded" and result.fire.key.startswith("manual:")
    finally:
        release.set()
        _stop(svc)
