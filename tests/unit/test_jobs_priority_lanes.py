"""Trading work is never starved by heavy jobs (REQ-OPS-SCHED-20,
REQ-QUAL-RES-14, REQ-LAB-PAR-6) and queued jobs show their place in the
queue (REQ-API-JOBS-7)."""

from __future__ import annotations

import threading
import time

import pytest

from stonks.app.job_lanes import PRIORITY_NORMAL, PRIORITY_TRADING, PriorityLane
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
    r = JobRunner(store, max_workers=2)
    yield r
    r.shutdown(wait=True)


def _wait_for(cond, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


# ---- the lane --------------------------------------------------------------------


def test_priority_lane_runs_trading_work_before_older_normal_work():
    lane = PriorityLane("test")
    gate = threading.Event()
    order: list[str] = []
    try:
        lane.submit(gate.wait, 5)
        a = lane.submit_at(PRIORITY_NORMAL, order.append, "normal")
        b = lane.submit_at(PRIORITY_TRADING, order.append, "trading")
        gate.set()
        a.result(5)
        b.result(5)
        assert order == ["trading", "normal"]
    finally:
        lane.shutdown(wait=True)


def test_priority_lane_worker_outlives_the_caller_like_a_pool_worker():
    """Not a daemon: a process that ends waits for the write in hand."""
    lane = PriorityLane("test")
    try:
        assert lane.submit(lambda: threading.current_thread().daemon).result(5) is False
    finally:
        lane.shutdown(wait=True)


def test_priority_lane_shutdown_cancels_waiting_work():
    lane = PriorityLane("test")
    gate = threading.Event()
    lane.submit(gate.wait, 5)
    waiting = lane.submit(time.sleep, 0)
    lane.shutdown(wait=False, cancel_futures=True)
    gate.set()
    assert waiting.cancelled()
    with pytest.raises(RuntimeError):
        lane.submit(time.sleep, 0)


def test_priority_lane_passes_errors_to_the_future():
    lane = PriorityLane("test")
    try:
        future = lane.submit(int, "x")
        with pytest.raises(ValueError):
            future.result(5)
        assert lane.submit(int, "7").result(5) == 7
    finally:
        lane.shutdown(wait=True)


# ---- the runner ------------------------------------------------------------------


def test_a_trading_ingest_jumps_the_lake_write_queue(runner):
    hold = threading.Event()
    order: list[str] = []
    runner.register("backup", lambda p, c: hold.wait(5), lock="lake_write", restart="wait")
    runner.register(
        "ingest", lambda p, c: order.append(p["name"]), lock="lake_write", restart="checkpoint"
    )
    first = runner.submit("backup", {})
    assert _wait_for(lambda: runner.store.get(first.id).status == "running")
    research = runner.submit("ingest", {"name": "ensure"})
    trading = runner.submit("ingest", {"name": "prices"}, priority=True)
    hold.set()
    runner.wait(research.id, timeout=5)
    runner.wait(trading.id, timeout=5)
    assert order == ["prices", "ensure"]


def test_queued_jobs_show_their_place_in_the_queue(runner):
    hold = threading.Event()
    runner.register("backup", lambda p, c: hold.wait(5), lock="lake_write", restart="wait")
    runner.register("ingest", lambda p, c: None, lock="lake_write", restart="checkpoint")
    first = runner.submit("backup", {})
    assert _wait_for(lambda: runner.store.get(first.id).status == "running")
    a = runner.submit("ingest", {})
    b = runner.submit("ingest", {})
    try:
        assert runner.store.get(first.id).queue_position is None
        assert runner.store.get(a.id).queue_position == 1
        assert runner.store.get(b.id).queue_position == 2
        c = runner.submit("ingest", {}, priority=True)
        assert runner.store.get(c.id).queue_position == 1
        assert runner.store.get(a.id).queue_position == 2
        positions = {j.id: j.queue_position for j in runner.store.list(limit=10, offset=0).items}
        assert positions[b.id] == 3 and positions[first.id] is None
        runner.cancel(a.id)
        assert runner.store.get(b.id).queue_position == 2
    finally:
        hold.set()
    runner.wait(b.id, timeout=5)
    assert runner.store.get(b.id).queue_position is None


def test_a_tick_starts_within_a_second_while_heavy_jobs_fill_every_worker(runner):
    """Lab runs fill the general pool and a backup holds the lake lane; the
    tick still starts at once on its own lane (REQ-QUAL-RES-14, LAB-PAR-6)."""
    hold = threading.Event()
    runner.register("lab_run", lambda p, c: hold.wait(10), cancellable=True, restart="wait")
    runner.register("backup", lambda p, c: hold.wait(10), lock="lake_write", restart="wait")
    runner.register("tick", lambda p, c: "ok", lock="tick", restart="wait", requeue=False)
    heavy = [runner.submit("lab_run", {}, owner_id=f"u{i}") for i in range(4)]
    heavy.append(runner.submit("backup", {}))
    assert _wait_for(lambda: sum(runner.store.get(j.id).status == "running" for j in heavy) == 3)
    try:
        began = time.monotonic()
        tick = runner.submit("tick", {}, owner_id="someone-else")
        final = runner.wait(tick.id, timeout=5)
        assert final.status == "succeeded"
        assert time.monotonic() - began < 1.0
    finally:
        hold.set()


# ---- the time limit of background jobs (REQ-QUAL-RES-7) ---------------------------


def _spin(params, ctx):
    while True:
        ctx.check_cancelled()
        time.sleep(0.01)


def test_a_research_job_past_its_time_limit_is_stopped_and_recorded(runner):
    runner.register("lab_run", _spin, cancellable=True, restart="wait")
    runner.register("ingest", _spin, lock="lake_write", restart="checkpoint")
    runner.register(
        "tick",
        lambda p, c: (time.sleep(0.3), c.check_cancelled()),
        lock="tick",
        restart="wait",
        time_limited=False,
    )
    jobs = [runner.submit(kind, {}) for kind in ("lab_run", "ingest")]
    tick = runner.submit("tick", {})
    assert _wait_for(lambda: all(runner.store.get(j.id).status == "running" for j in (*jobs, tick)))
    # a data job stops too, a tick never stops half way
    assert set(runner.stop_overdue(0.0)) == {j.id for j in jobs}
    for job in jobs:
        final = runner.wait(job.id, timeout=5)
        assert final.status == "failed"
        assert "time limit" in (final.error or "")
    assert runner.wait(tick.id, timeout=5).status == "succeeded"


def test_a_research_job_inside_its_time_limit_keeps_running(runner):
    runner.register("lab_run", _spin, cancellable=True, restart="wait")
    job = runner.submit("lab_run", {})
    assert _wait_for(lambda: runner.store.get(job.id).status == "running")
    try:
        assert runner.stop_overdue(3600.0) == []
    finally:
        runner.cancel(job.id)
    assert runner.wait(job.id, timeout=5).status == "cancelled"


def test_the_runner_enforces_its_time_limit_on_its_own(store):
    r = JobRunner(store, max_workers=1, progress_interval=0.02)
    try:
        r.set_time_limit(lambda: 0.05, check_seconds=0.02)
        r.register("lab_run", _spin, cancellable=True, restart="wait")
        job = r.submit("lab_run", {})
        final = r.wait(job.id, timeout=5)
        assert final.status == "failed" and "time limit" in (final.error or "")
    finally:
        r.shutdown(wait=True)
