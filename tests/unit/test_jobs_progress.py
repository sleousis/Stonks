"""Live job progress in the job store and runner (docs/design/live-progress.md)."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.jobs import (
    JobCancelled,
    JobContext,
    JobRunner,
    JobStore,
    ProgressWriter,
)
from stonks.core.clock import FakeClock
from stonks.core.progress import ProgressTracker, current, plan, step
from stonks.store.state import SqliteState


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    return JobStore(path)


class _Mono:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _running(store: JobStore, kind: str = "demo") -> str:
    job = store.create(kind, {})
    assert store.claim(job.id)
    return job.id


def _ctx(store: JobStore, job_id: str, clock=None) -> JobContext:
    ctx = JobContext(job_id=job_id, _store=store, tracker=ProgressTracker(clock=clock))
    ctx.tracker.start()
    return ctx


# ---- migration 064 ----------------------------------------------------------


def test_migration_064_adds_the_progress_columns(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as s:
        s.migrate()
        assert 64 in s.applied_migrations()
        jobs = {r["name"] for r in s.sql("PRAGMA table_info(jobs)")}
        runs = {r["name"] for r in s.sql("PRAGMA table_info(lab_runs)")}
        indexes = {r["name"] for r in s.sql("PRAGMA index_list(lab_runs)")}
    assert "progress_json" in jobs
    assert "job_id" in runs
    assert "idx_lab_runs_job" in indexes


# ---- the writer -------------------------------------------------------------


def test_writer_writes_at_most_twice_a_second(store):
    job_id = _running(store)
    mono = _Mono()
    writes: list[str] = []
    real = store.write_progress

    def spy(*args, **kw):
        writes.append(args[0])
        return real(*args, **kw)

    store.write_progress = spy  # type: ignore[method-assign]
    writer = ProgressWriter(store, interval=0.5, beat_seconds=15.0, monotonic=mono)
    ctx = _ctx(store, job_id)
    writer.add(ctx)
    with step("tuning", "Tuning", total=100, unit="trial", tracker=ctx.tracker) as s:
        for _ in range(20):  # 20 changes over 2 s, a tick every 0.1 s
            s.advance()
            writer.tick()
            mono.t += 0.1
    assert 3 <= len(writes) <= 4  # 2 s of changes
    job = store.get(job_id)
    assert job.progress_tree is not None
    assert job.steps[0].key == "tuning"
    assert (
        job.message is not None
        and job.message.startswith("Tuning: ")
        and "of 100 trials" in job.message
    )


def test_writer_skips_unchanged_jobs_until_the_heartbeat(store):
    job_id = _running(store)
    mono = _Mono()
    clock = FakeClock(datetime.now(UTC))
    writer = ProgressWriter(store, interval=0.5, beat_seconds=15.0, monotonic=mono)
    ctx = _ctx(store, job_id, clock)
    writer.add(ctx)
    writer.tick()
    first = store.get(job_id)
    writes = []
    real = store.write_progress
    store.write_progress = lambda *a, **k: (writes.append(a), real(*a, **k))[1]  # type: ignore[method-assign]
    for _ in range(20):
        mono.t += 0.5
        writer.tick()
    assert writes == []  # 10 s, nothing moved
    mono.t += 5.5
    clock.advance(timedelta(seconds=16))
    writer.tick()
    assert len(writes) == 1
    beat = store.get(job_id)
    assert beat.alive_at is not None and first.alive_at is not None
    assert beat.alive_at > first.alive_at
    assert beat.updated_at == first.updated_at


def test_a_failed_write_never_raises_and_is_retried(store):
    job_id = _running(store)
    mono = _Mono()
    writer = ProgressWriter(store, interval=0.5, monotonic=mono)
    ctx = _ctx(store, job_id)
    writer.add(ctx)
    calls = {"n": 0}
    real = store.write_progress

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database is locked")
        return real(*a, **k)

    store.write_progress = flaky  # type: ignore[method-assign]
    ctx.progress(0.3, "working")
    writer.tick()  # fails, logged
    mono.t += 0.5
    writer.tick()  # retried
    assert store.get(job_id).progress == pytest.approx(0.3)


def test_progress_writes_never_touch_a_finished_job(store):
    job_id = _running(store)
    ctx = _ctx(store, job_id)
    ctx.progress(0.5, "half")
    store.finish(job_id, "failed", error="x")
    late = store.write_progress(job_id, 0.9, "late", json.dumps(ctx.tracker.snapshot()))
    job = store.get(job_id)
    assert late is False
    assert (job.progress, job.message) == (0.5, "half")


def test_a_cancel_message_is_kept_over_later_writes(store):
    job_id = _running(store)
    store.request_cancel(job_id, "cancellation requested")
    store.write_progress(job_id, 0.4, "Tuning: trial 3 of 4", "{}")
    job = store.get(job_id)
    assert job.message == "cancellation requested"
    assert job.cancel_requested is True


# ---- the runner -------------------------------------------------------------


def _wait(runner: JobRunner, job_id: str):
    return runner.wait(job_id, timeout=20)


def test_handlers_report_ambient_steps_and_the_tree_is_frozen(store):
    seen = threading.Event()
    release = threading.Event()

    def handler(params, ctx):
        plan([("load", "Loading data", 1), ("work", "Working", 3), ("tail", "Tail", 1)])
        with step("load", "Loading data"):
            pass
        with step("work", "Working", total=4, unit="item") as s:
            s.advance(2)
            seen.set()
            release.wait(10)
        current().child_status("tail", "skipped")
        return {"ok": True}

    runner = JobRunner(store, max_workers=1, progress_interval=0.05)
    runner.register("demo", handler)
    try:
        job = runner.submit("demo", {})
        assert seen.wait(10)
        deadline = datetime.now(UTC) + timedelta(seconds=10)
        live = store.get(job.id)
        while not live.steps and datetime.now(UTC) < deadline:
            live = store.get(job.id)
        assert [s.key for s in live.steps] == ["work"]
        assert live.steps[0].done == 2
        assert 0.2 < live.progress < 0.6
        release.set()
        done = _wait(runner, job.id)
    finally:
        release.set()
        runner.shutdown()
    tree = done.progress_tree
    assert done.status == "succeeded" and tree is not None
    assert tree.root.status == "done"
    assert [c.status for c in tree.root.children] == ["done", "done", "skipped"]
    assert tree.fraction == 1.0 and tree.eta_seconds is None
    assert done.steps == []


def test_the_bar_never_goes_back_while_the_end_of_a_job_is_stored(store):
    """Between the last live read and the stored end, a reader gets the
    stored row, which was up to one write interval old (REQ-LAB-PROG-3)."""
    runner = JobRunner(store, max_workers=1, progress_interval=60)
    seen: list[float] = []

    def work(params: dict, ctx: JobContext) -> None:
        with step("load", "Loading", total=4) as load:
            load.advance(3)
            seen.append(store.get(ctx.job_id).progress)

    real = store.finish

    def finish(job_id, *args, **kwargs):
        seen.append(store.get(job_id).progress)
        return real(job_id, *args, **kwargs)

    store.finish = finish
    runner.register("demo", work)
    job = runner.submit("demo", {})
    assert _wait(runner, job.id).status == "succeeded"
    runner.shutdown(wait=True)
    assert seen[0] > 0
    assert seen[1] >= seen[0]


def test_a_failing_handler_freezes_its_step_failed(store):
    def handler(params, ctx):
        with step("fit", "Fitting"):
            raise RuntimeError("bad")

    runner = JobRunner(store, max_workers=1)
    runner.register("demo", handler)
    try:
        done = _wait(runner, runner.submit("demo", {}).id)
    finally:
        runner.shutdown()
    assert done.status == "failed"
    assert done.progress_tree is not None
    assert done.progress_tree.root.children[0].status == "failed"
    assert done.progress_tree.root.status == "failed"


def test_a_cancelled_job_freezes_cancelled(store):
    started = threading.Event()
    go = threading.Event()

    def handler(params, ctx):
        with ctx.step("tuning", "Tuning", total=5, unit="trial"):
            started.set()
            go.wait(10)  # hold until the test has read the cancel request
            ctx.check_cancelled()
        return

    runner = JobRunner(store, max_workers=1)
    runner.register("lab", handler, cancellable=True)
    try:
        job = runner.submit("lab", {})
        assert started.wait(10)
        requested = runner.cancel(job.id)
        assert requested.cancel_requested is True
        assert requested.message == "cancellation requested"
        go.set()
        done = _wait(runner, job.id)
    finally:
        go.set()
        runner.shutdown()
    assert done.status == "cancelled"
    assert done.cancel_requested is False
    tree = done.progress_tree
    assert tree is not None and tree.root.children[0].status == "cancelled"


def test_legacy_progress_still_moves_the_bar(store):
    gate = threading.Event()
    seen = threading.Event()

    def handler(params, ctx):
        ctx.progress(0.4, "fetching")
        seen.set()
        gate.wait(10)
        return 1

    runner = JobRunner(store, max_workers=1, progress_interval=0.05)
    runner.register("old", handler)
    try:
        job = runner.submit("old", {})
        assert seen.wait(10)
        deadline = datetime.now(UTC) + timedelta(seconds=10)
        live = store.get(job.id)
        while live.message != "fetching" and datetime.now(UTC) < deadline:
            live = store.get(job.id)
        assert live.progress == pytest.approx(0.4)
        assert live.message == "fetching"
        gate.set()
        assert _wait(runner, job.id).progress == 1.0
    finally:
        gate.set()
        runner.shutdown()


def test_a_context_without_a_runner_writes_directly(store):
    job_id = _running(store)
    ctx = JobContext(job_id=job_id, _store=store)
    ctx.progress(0.25, "direct")
    job = store.get(job_id)
    assert (job.progress, job.message) == (0.25, "direct")


# ---- reads ------------------------------------------------------------------


def test_cancellable_follows_the_kind_and_status(store):
    runner = JobRunner(store, max_workers=1)
    gate = threading.Event()
    runner.register("lab", lambda p, c: gate.wait(10), cancellable=True)
    runner.register("tick", lambda p, c: gate.wait(10), lock="tick")
    try:
        queued = store.create("tick", {})
        assert store.get(queued.id).cancellable is True
        assert store.claim(queued.id)
        assert store.get(queued.id).cancellable is False
        lab = store.create("lab", {})
        assert store.claim(lab.id)
        assert store.get(lab.id).cancellable is True
        store.finish(lab.id, "succeeded")
        assert store.get(lab.id).cancellable is False
    finally:
        gate.set()
        runner.shutdown()


def test_lists_carry_steps_but_not_the_tree(store):
    job_id = _running(store)
    ctx = _ctx(store, job_id)
    with ctx.step("tuning", "Tuning", total=3, unit="trial"):
        store.write_progress(job_id, 0.1, "x", json.dumps(ctx.tracker.snapshot()))
    page = store.list()
    (row,) = page.items
    assert row.progress_tree is None
    assert [s.key for s in row.steps] == ["tuning"]
    assert row.server_time is not None
    assert store.get(job_id).progress_tree is not None


def test_a_terminal_job_never_shows_running_steps(store):
    job_id = _running(store)
    ctx = _ctx(store, job_id)
    with ctx.step("tuning", "Tuning"):
        store.write_progress(job_id, 0.1, "x", json.dumps(ctx.tracker.snapshot()))
    store.recover_interrupted()  # the process died with the step running
    job = store.get(job_id)
    assert job.status == "interrupted"
    assert job.progress_tree is not None
    assert job.progress_tree.root.children[0].status == "failed"
    assert job.steps == []


def test_unreadable_progress_json_is_ignored(store):
    job_id = _running(store)
    store.write_progress(job_id, 0.1, "x", "not json")
    job = store.get(job_id)
    assert job.progress_tree is None and job.steps == []


def test_jobs_cancelled_flag_needs_a_running_job(store):
    job = store.create("demo", {})
    assert store.get(job.id).cancel_requested is False


def test_job_cancelled_is_still_a_base_exception():
    assert not issubclass(JobCancelled, Exception)


# ---- the progress thread ends with the runner -------------------------------


def _progress_thread(runner: JobRunner) -> threading.Thread:
    thread = runner._writer._thread
    assert thread is not None
    return thread


@pytest.mark.parametrize("wait", [True, False])
def test_a_stop_ends_the_progress_thread(store, wait):
    """The API stops its runner with ``wait=False``. The thread used to go on
    reading the settings of a closed app until the process ended."""
    runner = JobRunner(store, max_workers=1, progress_interval=0.01)
    runner.register("demo", lambda params, ctx: None)
    job = runner.submit("demo", {})
    assert runner.wait(job.id, timeout=5).status == "succeeded"
    thread = _progress_thread(runner)
    assert thread.is_alive()
    runner.shutdown(wait=wait)
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_a_job_that_outlives_the_stop_keeps_its_progress(store):
    """``wait=False`` lets a running tick or ingest end by itself: its
    progress is written until then, and the thread ends after it."""
    runner = JobRunner(store, max_workers=1, progress_interval=0.01)
    started, gate = threading.Event(), threading.Event()

    def work(params: dict, ctx: JobContext) -> None:
        started.set()
        gate.wait(10)

    runner.register("demo", work)
    job = runner.submit("demo", {})
    assert started.wait(5)
    thread = _progress_thread(runner)
    runner.shutdown(wait=False)
    written = threading.Event()
    real = store.write_progress
    store.write_progress = lambda *a, **k: (real(*a, **k), written.set())[0]
    try:
        with runner._guard:
            ctx = runner._contexts[job.id]
        with step("late", "Late", tracker=ctx.tracker):
            assert written.wait(5)
        assert thread.is_alive()
    finally:
        gate.set()
    assert runner.wait(job.id, timeout=5).status == "succeeded"
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_a_job_added_while_the_writer_drains_still_gets_a_thread(store):
    """A job that passed the stop check just before the stop."""
    writer = ProgressWriter(store, interval=0.01)
    writer.start()
    first = writer._thread
    assert first is not None
    writer.drain()
    first.join(timeout=5)
    assert not first.is_alive()
    ctx = _ctx(store, _running(store))
    writer.add(ctx)
    writer.start()
    second = writer._thread
    assert second is not None and second.is_alive()
    writer.remove(ctx.job_id)
    second.join(timeout=5)
    assert not second.is_alive()


def test_a_read_as_the_job_ends_never_shows_older_progress(store):
    """REQ-LAB-PROG-3: the end of a job stores its last progress and then
    drops the live tree. A read in that moment shows the stored one."""
    job_id = _running(store)
    ctx = _ctx(store, job_id)
    writer = ProgressWriter(store)
    writer.add(ctx)
    with step("tuning", "Tuning", total=10, unit="trial", tracker=ctx.tracker) as tuning:
        tuning.advance()
        writer.flush(job_id)
        tuning.advance(8)

        def ended_just_now(_job_id: str) -> None:
            writer.flush(job_id)
            writer.remove(job_id)

        store.live_progress = ended_just_now
        assert store.get(job_id).progress == pytest.approx(0.9)
