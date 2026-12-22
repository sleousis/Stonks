"""A pool worker sends at most 4 batches a second, and a change reaches
the console within about 1.75 seconds (REQ-LAB-PERF-3, partial: the
requirement asks for 1 second, but the writer stays at one write a second
because each write takes the state write lock, performance plan row 2).

The path of a change: a pool worker's reporter (at most every
``_REPORT_INTERVAL``), the job's progress writer (every
``progress_interval``), then the console's event stream, which reads the
job every ``sse_poll_seconds``. The sum of the three waits is the worst
case."""

from __future__ import annotations

import inspect
import threading
import time

import pytest

from stonks.api.app import create_app
from stonks.app.jobs import PROGRESS_WRITE_SECONDS, JobRunner, JobStore
from stonks.core.progress import WorkerReporter, step, tracking
from stonks.lab import parallel
from stonks.store.state import SqliteState


def _default(fn, name: str) -> float:
    return float(inspect.signature(fn).parameters[name].default)


def test_the_worst_case_path_of_a_change_stays_under_two_seconds():
    worker = parallel._REPORT_INTERVAL
    writer = _default(JobRunner.__init__, "progress_interval")
    stream = _default(create_app, "sse_poll_seconds")
    assert worker <= 0.25  # at most 4 batches a second
    assert writer == PROGRESS_WRITE_SECONDS
    assert worker + writer + stream <= 1.75


@pytest.fixture
def store(tmp_path) -> JobStore:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    return JobStore(path)


def test_a_change_in_a_running_job_is_stored_within_the_writer_interval(store):
    changed = threading.Event()
    release = threading.Event()

    def handler(params, ctx):
        with step("work", "Working", total=10, unit="trial") as s:
            time.sleep(1.5)  # past the first writes
            s.advance(3)
            changed.set()
            release.wait(10)
        return {}

    runner = JobRunner(store, max_workers=1)
    runner.register("demo", handler, restart="wait")
    try:
        job = runner.submit("demo", {})
        assert changed.wait(10)
        at = time.monotonic()
        seen = None
        while time.monotonic() - at < 5:
            live = store.get(job.id)
            if live.steps and live.steps[-1].done == 3:
                seen = time.monotonic() - at
                break
            time.sleep(0.01)
        assert seen is not None
        # The writer's interval plus room for a slow shared runner.
        assert seen < PROGRESS_WRITE_SECONDS + 0.4, seen
    finally:
        release.set()
        runner.shutdown(wait=True)


def test_a_held_back_worker_change_is_sent_once_the_interval_passes():
    """A change coalesced away is not left waiting for the next change: it
    goes out when the interval ends, even if nothing else moves."""
    sent: list[tuple[float, list]] = []
    start = time.monotonic()
    reporter = WorkerReporter(lambda batch: sent.append((time.monotonic(), batch)))
    release = threading.Event()

    def task():
        with tracking(reporter), step("task-0", "Trial 1", total=10, unit="day") as t:
            t.advance()  # the first batch goes at once
            t.advance()  # held back by the interval
            release.wait(5)

    worker = threading.Thread(target=task)
    worker.start()
    try:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if any(m.done == 2 for _, batch in sent for m in batch):
                break
            time.sleep(0.01)
        got = [at - start for at, batch in sent if any(m.done == 2 for m in batch)]
        assert got and got[0] < 0.6, got
    finally:
        release.set()
        worker.join(5)


def test_a_busy_worker_sends_at_most_four_batches_a_second():
    sent: list[float] = []
    reporter = WorkerReporter(lambda batch: sent.append(time.monotonic()))
    with tracking(reporter), step("task-0", "Trial 1", total=10_000, unit="day") as t:
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            t.advance()
            time.sleep(0.001)
    # Four a second at most, plus the first at once and the task's end.
    assert len(sent) <= 6, len(sent)
