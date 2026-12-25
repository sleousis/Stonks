"""A queued lab job shows its place in the queue and why it waits
(REQ-LAB-PAR-7): behind other jobs, for a lab worker, for one of the
person's own lab jobs to end, for free memory, or for a restart."""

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


def _wait_for(cond, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


def test_a_job_behind_others_waits_in_the_queue(store):
    runner = JobRunner(store, max_workers=1)
    hold = threading.Event()
    runner.register("lab_run", lambda p, c: hold.wait(5), cancellable=True, restart="wait")
    try:
        first = runner.submit("lab_run", {})
        assert _wait_for(lambda: store.get(first.id).status == "running")
        a = runner.submit("lab_run", {})
        b = runner.submit("lab_run", {})
        assert store.get(first.id).wait_reason is None
        got = store.get(b.id)
        assert (got.queue_position, got.wait_reason) == (2, "queue")
        assert store.get(a.id).wait_reason == "queue"
        listed = {j.id: j.wait_reason for j in store.list(limit=10, offset=0).items}
        assert listed[b.id] == "queue"
        hold.set()
        assert runner.wait(b.id, timeout=10).status == "succeeded"
        assert store.get(b.id).wait_reason is None
    finally:
        hold.set()
        runner.shutdown(wait=True)


def test_a_job_the_fairness_cap_holds_waits_for_the_persons_own_jobs(store):
    runner = JobRunner(store, max_workers=2)
    runner.gate_retry_seconds = 0.05
    hold = threading.Event()
    runner.register("lab_run", lambda p, c: hold.wait(5), cancellable=True, restart="wait")
    runner.set_start_gate(lambda kind, owner: False)
    try:
        job = runner.submit("lab_run", {}, owner_id="u1")
        assert _wait_for(lambda: store.get(job.id).wait_reason == "own_limit")
        assert store.get(job.id).status == "queued"
    finally:
        runner.set_start_gate(None)
        hold.set()
        runner.shutdown(wait=True)


def test_a_job_short_memory_holds_says_memory_and_not_the_persons_own_jobs(store):
    class _Short:
        def holds_starts(self) -> bool:
            return True

    runner = JobRunner(store, max_workers=2)
    runner.gate_retry_seconds = 0.05
    runner.register("lab_run", lambda p, c: None, cancellable=True, restart="wait")
    runner._memory_guard = _Short()
    runner.set_start_gate(lambda kind, owner: True)  # the cap is not the reason
    try:
        job = runner.submit("lab_run", {}, owner_id="u1")
        assert _wait_for(lambda: store.get(job.id).wait_reason == "memory")
        runner._memory_guard = None
        assert runner.wait(job.id, timeout=10).status == "succeeded"
    finally:
        runner.shutdown(wait=True)


def test_a_job_for_a_lab_worker_waits_for_one_with_its_place(store):
    first = store.create("lab_run", {}, executor="worker")
    second = store.create("lab_sweep", {}, executor="worker")
    store.create("backtest", {})  # a local job is not in the worker queue
    a, b = store.get(first.id), store.get(second.id)
    assert (a.queue_position, a.wait_reason) == (1, "lab_worker")
    assert (b.queue_position, b.wait_reason) == (2, "lab_worker")
    listed = {j.id: (j.queue_position, j.wait_reason) for j in store.list(limit=10, offset=0).items}
    assert listed[second.id] == (2, "lab_worker")


def test_a_job_asked_for_during_a_restart_waits_for_the_restart(store):
    job = store.create("lab_run", {}, held=True)
    got = store.get(job.id)
    assert (got.queue_position, got.wait_reason) == (None, "restart")


def test_running_and_finished_jobs_have_no_wait_reason(store):
    job = store.create("lab_run", {}, executor="worker")
    store.finish(job.id, "succeeded", result={})
    assert store.get(job.id).wait_reason is None
    assert store.get(job.id).queue_position is None


def test_the_event_stream_carries_the_place_and_the_reason(store):
    from stonks.api.routers.jobs import _event, _snapshot

    first = store.create("lab_run", {}, executor="worker")
    second = store.create("lab_run", {}, executor="worker")
    event = _event(store.get(second.id))
    assert (event.queue_position, event.wait_reason) == (2, "lab_worker")
    before = _snapshot(store.get(second.id))
    store.finish(first.id, "cancelled")
    assert _snapshot(store.get(second.id)) != before  # one place nearer: a new event
