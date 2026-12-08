"""The memory guard trips once, then waits (review of PR #174).

The guard samples the whole process. After it stops the research jobs the
process memory may stay over the limit for a while (the allocator keeps
freed pages, other work holds memory). Without hysteresis every new
backtest would be stopped on its first sample. So the guard collects
garbage and measures again before it stops anything, trips once, and only
trips again after memory fell below the reset level and rose over the
limit, or when memory grows past the trip and the job started after it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.memory_guard import MemoryGuard

GB = 2**30
LIMIT = 10 * GB
T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


class FakeRunner:
    """Running research jobs with their start times; records each ask."""

    def __init__(self) -> None:
        self.jobs: dict[str, datetime] = {}
        self.asked: list[tuple[str, datetime | None]] = []
        self.stopped: set[str] = set()

    def start(self, job_id: str, at: datetime) -> None:
        self.jobs[job_id] = at

    def abort_research(self, reason: str, *, started_after: datetime | None = None) -> list[str]:
        self.asked.append((reason, started_after))
        out = []
        for job_id, at in self.jobs.items():
            if job_id in self.stopped:
                continue
            if started_after is not None and at <= started_after:
                continue
            self.stopped.add(job_id)
            out.append(job_id)
        return out


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def tick(self, seconds: float = 5) -> datetime:
        self.now += timedelta(seconds=seconds)
        return self.now


@pytest.fixture
def rig():
    runner = FakeRunner()
    clock = Clock()
    reading = {"bytes": 1 * GB, "after_gc": None}
    collected: list[int] = []
    notices: list[str] = []

    def probe() -> int:
        return reading["bytes"]

    def collect() -> None:
        collected.append(1)
        if reading["after_gc"] is not None:
            reading["bytes"] = reading["after_gc"]
            reading["after_gc"] = None

    guard = MemoryGuard(
        runner,  # type: ignore[arg-type]
        limit=lambda: LIMIT,
        probe=probe,
        collect=collect,
        now=clock,
        notify=notices.append,
    )
    return guard, runner, clock, reading, collected, notices


def test_garbage_is_collected_and_memory_measured_again_before_any_stop(rig):
    guard, runner, clock, reading, collected, notices = rig
    runner.start("a", clock.tick())
    reading["bytes"], reading["after_gc"] = 11 * GB, 9 * GB
    assert guard.check() == []
    assert collected == [1]
    assert runner.asked == [] and notices == []


def test_one_trip_stops_the_running_jobs_and_notifies_once(rig):
    guard, runner, clock, reading, collected, notices = rig
    runner.start("a", clock.tick())
    reading["bytes"] = 11 * GB
    clock.tick()
    assert guard.check() == ["a"]
    assert len(notices) == 1
    assert "11.0 GB" in notices[0] and "1 research job" in notices[0]
    # memory stays high: no more asks, no more notices
    for _ in range(5):
        clock.tick()
        assert guard.check() == []
    assert len(runner.asked) == 1
    assert len(notices) == 1


def test_a_job_started_after_the_trip_runs_while_memory_does_not_grow(rig):
    guard, runner, clock, reading, _collected, notices = rig
    runner.start("a", clock.tick())
    reading["bytes"] = 11 * GB
    clock.tick()
    assert guard.check() == ["a"]
    runner.start("b", clock.tick())  # a new backtest while memory is still high
    for value in (11 * GB, 10.8 * GB, 11 * GB):
        reading["bytes"] = int(value)
        clock.tick()
        assert guard.check() == []
    assert "b" not in runner.stopped
    assert len(notices) == 1


def test_a_newer_job_is_stopped_when_memory_grows_past_the_trip(rig):
    guard, runner, clock, reading, _collected, notices = rig
    runner.start("a", clock.tick())
    reading["bytes"] = 11 * GB
    trip = clock.tick()
    assert guard.check() == ["a"]
    runner.start("old-op", trip - timedelta(seconds=1))  # not research, never asked again
    runner.start("b", clock.tick())
    reading["bytes"] = 13 * GB
    clock.tick()
    assert guard.check() == ["b"]
    assert runner.asked[-1][1] == trip  # only jobs newer than the last trip
    assert "old-op" not in runner.stopped
    assert len(notices) == 2  # a second trip, one notice


def test_the_guard_rearms_only_below_the_reset_level(rig):
    guard, runner, clock, reading, _collected, _notices = rig
    runner.start("a", clock.tick())
    reading["bytes"] = 11 * GB
    clock.tick()
    assert guard.check() == ["a"]
    runner.start("b", clock.tick())
    reading["bytes"] = 9 * GB  # under the limit, over the reset level (85 percent)
    clock.tick()
    assert guard.check() == []
    reading["bytes"] = int(10.5 * GB)  # over the limit again, but under the trip reading
    clock.tick()
    assert guard.check() == []
    assert "b" not in runner.stopped
    reading["bytes"] = 8 * GB  # below the reset level: armed again
    clock.tick()
    assert guard.check() == []
    reading["bytes"] = int(10.5 * GB)
    clock.tick()
    assert guard.check() == ["b"]
    assert runner.asked[-1][1] is None  # a fresh trip asks every running job


def test_a_failing_notice_never_breaks_the_guard():
    runner = FakeRunner()
    runner.start("a", T0)

    def boom(_text: str) -> None:
        raise RuntimeError("no router")

    guard = MemoryGuard(
        runner,  # type: ignore[arg-type]
        limit=lambda: LIMIT,
        probe=lambda: 11 * GB,
        collect=lambda: None,
        now=lambda: T0 + timedelta(seconds=1),
        notify=boom,
    )
    assert guard.check() == ["a"]


def test_the_real_runner_leaves_jobs_started_before_the_cutoff(tmp_path):
    import time

    from stonks.app.jobs import JobRunner, JobStore
    from stonks.store.state import SqliteState

    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    runner = JobRunner(JobStore(path), max_workers=1)
    release = {"go": False}

    def handler(params, ctx):
        from stonks.core.cancel import checkpoint

        while not release["go"]:
            checkpoint()
            time.sleep(0.02)
        return {}

    runner.register("backtest", handler, cancellable=True)
    try:
        job = runner.submit("backtest", {})
        deadline = time.monotonic() + 20
        while runner.store.get(job.id).status != "running":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        started = runner.store.get(job.id).started_at
        assert started is not None
        assert runner.abort_research("x", started_after=started) == []
        assert runner.abort_research("x", started_after=started - timedelta(seconds=1)) == [job.id]
    finally:
        release["go"] = True
        runner.shutdown()
