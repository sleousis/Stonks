"""A drain holds the jobs that were already waiting (REQ-OPS-CD-43), and a
job keeps its place before research work through a restart
(REQ-OPS-SCHED-20)."""

from __future__ import annotations

import threading
import time

import pytest

from stonks.app.jobs import JobRunner, JobStore
from stonks.store.state import SqliteState


@pytest.fixture
def store(tmp_path) -> JobStore:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    return JobStore(path)


@pytest.fixture
def runner(store):
    r = JobRunner(store, max_workers=1)
    r.gate_retry_seconds = 0.05
    yield r
    r.shutdown(wait=True)


def _wait_for(cond, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


class _Work:
    """A handler that notes who started and lets the first one block."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.gate = threading.Event()

    def __call__(self, params, ctx):
        self.started.append(params["name"])
        if params.get("block"):
            self.gate.wait(5)


@pytest.fixture
def work():
    w = _Work()
    yield w
    w.gate.set()


def test_a_drain_holds_jobs_that_were_queued_before_it(runner, work):
    runner.register("lab_run", work, restart="wait")
    runner.submit("lab_run", {"name": "first", "block": True})
    waiting = [runner.submit("lab_run", {"name": n}) for n in ("second", "third")]
    assert _wait_for(lambda: work.started == ["first"])

    runner.hold()
    work.gate.set()

    assert _wait_for(lambda: all(runner.store.get(j.id).held for j in waiting))
    assert runner.running_local() == []
    assert work.started == ["first"]

    runner.release_held(paused_only=True)
    assert _wait_for(lambda: work.started == ["first", "second", "third"])
    for job in waiting:
        assert runner.wait(job.id, timeout=5).status == "succeeded"


def test_a_job_the_start_gate_put_back_never_starts_while_the_app_drains(runner, work):
    runner.register("lab_run", work, restart="wait")
    may_start = threading.Event()
    runner.set_start_gate(lambda kind, owner: may_start.is_set())
    job = runner.submit("lab_run", {"name": "deferred"})
    assert _wait_for(lambda: runner.wait_reason(job.id) == "own_limit")

    runner.hold()
    may_start.set()

    assert _wait_for(lambda: runner.store.get(job.id).held)
    assert work.started == []
    runner.release_held(paused_only=True)
    assert runner.wait(job.id, timeout=5).status == "succeeded"


def test_a_job_two_drains_held_is_listed_by_each(runner, work):
    """The drain lists the jobs held since it began, so the second hold
    counts from the second drain."""
    runner.register("lab_run", work, restart="wait")
    runner.hold()
    job = runner.submit("lab_run", {"name": "again"})
    with runner.store._state() as state:
        state.execute("UPDATE jobs SET held_at = '2020-01-01T00:00:00+00:00'")
    runner.store.hold_queued([job.id])
    with runner.store._state() as state:
        [row] = state.sql("SELECT held_at FROM jobs WHERE id = ?", [job.id])
    assert row["held_at"] > "2021"


def test_a_job_given_back_to_its_lane_no_longer_waits_for_the_restart(runner, work):
    runner.register("lab_run", work, restart="wait")
    runner.hold()
    first = runner.submit("lab_run", {"name": "first", "block": True})
    second = runner.submit("lab_run", {"name": "second"})
    assert runner.store.get(second.id).wait_reason == "restart"
    runner.release_held(paused_only=True)
    assert _wait_for(lambda: runner.store.get(first.id).status == "running")
    waiting = runner.store.get(second.id)
    assert (waiting.wait_reason, waiting.queue_position) == ("queue", 1)


def test_the_backup_a_deploy_takes_still_runs_during_the_drain(runner, work):
    runner.register("backup", work)
    runner.hold()
    job = runner.submit("backup", {"name": "backup"}, during_drain=True)
    assert runner.wait(job.id, timeout=5).status == "succeeded"


def test_a_drain_lifted_while_a_job_is_put_back_starts_it_again(runner, work, monkeypatch):
    """The lift comes after the job was marked held and before its worker let
    go of it: it must not stay held for ever."""
    runner.register("lab_run", work, restart="wait")
    runner.submit("lab_run", {"name": "first", "block": True})
    job = runner.submit("lab_run", {"name": "second"})
    real = runner.store.hold_queued

    def lift_right_after(ids):
        count = real(ids)
        runner.release_held(paused_only=True)
        return count

    monkeypatch.setattr(runner.store, "hold_queued", lift_right_after)
    runner.hold()
    work.gate.set()
    assert _wait_for(lambda: runner.store.get(job.id).status == "succeeded")
    assert work.started == ["first", "second"]


def test_a_job_that_cannot_be_marked_held_is_tried_again_not_lost(runner, work, monkeypatch):
    runner.register("lab_run", work, restart="wait")
    runner.submit("lab_run", {"name": "first", "block": True})
    job = runner.submit("lab_run", {"name": "second"})
    real, tries = runner.store.hold_queued, []

    def flaky(ids):
        tries.append(ids)
        if len(tries) == 1:
            raise RuntimeError("no room on the disk")
        return real(ids)

    monkeypatch.setattr(runner.store, "hold_queued", flaky)
    runner.hold()
    work.gate.set()
    assert _wait_for(lambda: runner.store.get(job.id).held)
    assert work.started == ["first"]


def test_a_stop_keeps_a_job_the_start_gate_put_back(store, work):
    runner = JobRunner(store, max_workers=1)
    runner.gate_retry_seconds = 0.05
    runner.register("lab_run", work, restart="wait")
    runner.set_start_gate(lambda kind, owner: False)
    job = runner.submit("lab_run", {"name": "deferred"})
    assert _wait_for(lambda: runner.wait_reason(job.id) == "own_limit")
    runner.shutdown(wait=True, keep_queued=True)
    assert _wait_for(lambda: runner.store.get(job.id).held)
    assert runner.store.get(job.id).status == "queued"


def _three_waiting(runner, work) -> None:
    runner.register("ingest", work, lock="lake_write")
    runner.submit("ingest", {"name": "running", "block": True})
    assert _wait_for(lambda: work.started == ["running"])
    runner.submit("ingest", {"name": "user"})
    runner.submit("ingest", {"name": "scheduled"}, priority=True)


def test_trading_work_keeps_its_place_after_a_drain_is_lifted(runner, work):
    _three_waiting(runner, work)
    blocker = threading.Event()
    runner.hold()
    work.gate.set()
    assert _wait_for(lambda: len([j for j in runner.store.queued_local() if j.held]) == 2)
    # the lane is busy again while both come back, so the order is the lane's
    lane = runner._lane_executor("lake_write")
    lane.submit(blocker.wait, 5)
    runner.release_held(paused_only=True)
    blocker.set()
    assert _wait_for(lambda: len(work.started) == 3)
    assert work.started == ["running", "scheduled", "user"]


def test_trading_work_keeps_its_place_after_a_restart(store, work):
    first = JobRunner(store, max_workers=1)
    _three_waiting(first, work)
    threading.Timer(0.05, work.gate.set).start()
    first.shutdown(wait=True, keep_queued=True)
    assert work.started == ["running"]

    second = JobRunner(store, max_workers=1)
    second.register("ingest", work, lock="lake_write")
    blocker = threading.Event()
    second._lane_executor("lake_write").submit(blocker.wait, 5)
    try:
        second.release_held()
        blocker.set()
        assert _wait_for(lambda: len(work.started) == 3)
        assert work.started == ["running", "scheduled", "user"]
    finally:
        second.shutdown(wait=True)


def test_a_job_the_start_gate_put_back_counts_in_its_lane_again(runner, work):
    """``lane_waiting`` (what lets a long writer give way) sees the retry,
    and it goes before research work that waits."""
    runner.register("ingest", work, lock="lake_write")
    may_start = threading.Event()
    runner.set_start_gate(lambda kind, owner: may_start.is_set())
    runner.gate_retry_seconds = 0.2
    job = runner.submit("ingest", {"name": "scheduled"}, priority=True)
    assert _wait_for(lambda: runner.wait_reason(job.id) == "own_limit")
    blocker = threading.Event()
    lane = runner._lane_executor("lake_write")
    lane.submit(blocker.wait, 5)
    lane.submit(work.started.append, "research")
    may_start.set()
    try:
        assert _wait_for(lambda: runner.lane_waiting("lake_write") == 1, seconds=2)
    finally:
        blocker.set()
    assert runner.wait(job.id, timeout=5).status == "succeeded"
    assert _wait_for(lambda: len(work.started) == 2)
    assert work.started == ["scheduled", "research"]
