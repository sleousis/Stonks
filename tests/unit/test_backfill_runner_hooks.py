"""The runner's hooks for a host process (the app's backfill job): a stop
request ends the run between batches with no unit marked in flight, and a
write gate wraps every write so the host can share the lake. No network,
no lake."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.ingest.backfill.base import BackfillContext, BackfillPhase, Outcome
from stonks.ingest.backfill.budget import CallBudget
from stonks.ingest.backfill.runner import BackfillRunner, StopRun
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import BackfillState, Unit, UnitSpec

NOW = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


class _Phase(BackfillPhase):
    phase_id = "edgarish"
    order = 1
    title = "Edgar-like"
    batch_size = 2
    metered = False

    def __init__(self, keys: list[str]) -> None:
        self._keys = keys
        self.writes: list[list[str]] = []
        self.on_write: Any = None

    def list_units(self, ctx: BackfillContext) -> Iterable[UnitSpec]:
        return [UnitSpec(k) for k in self._keys]

    def estimate(self, unit: Unit) -> int:
        return 0

    def fetch(self, ctx: BackfillContext, unit: Unit) -> Any:
        return unit.key

    def write(
        self, ctx: BackfillContext, fetched: Sequence[tuple[Unit, Any]]
    ) -> dict[str, Outcome]:
        keys = [unit.key for unit, _ in fetched]
        self.writes.append(keys)
        if self.on_write is not None:
            self.on_write(keys)
        return {k: Outcome(rows=1) for k in keys}


def _runner(state, phase: BackfillPhase, **hooks: Any) -> tuple[BackfillRunner, BackfillState]:
    bstate = BackfillState(state, clock=lambda: NOW)
    ctx = BackfillContext(
        source=None,  # type: ignore[arg-type]
        lake=None,  # type: ignore[arg-type]
        state=bstate,
        settings=BackfillSettings(network_threads=1),
        make_pipeline=lambda source: None,  # type: ignore[arg-type,return-value]
        clock=lambda: NOW,
    )
    budget = CallBudget(daily_budget=1000, requests_per_minute=60_000, clock=lambda: NOW)
    runner = BackfillRunner(
        ctx, [phase], budget, until_budget=True, clock=lambda: NOW, sleep=lambda s: None, **hooks
    )
    return runner, bstate


def test_a_stop_request_ends_the_run_between_batches(state):
    phase = _Phase(["A", "B", "C", "D", "E", "F"])
    stop = {"now": False}
    phase.on_write = lambda keys: stop.update(now=True)
    runner, bstate = _runner(state, phase, should_stop=lambda: stop["now"])
    report = runner.run()
    assert report.stopped == "stopped"
    # the batch in flight is stored, nothing new is fetched after the request
    assert sum(len(w) for w in phase.writes) <= 4
    summary = bstate.summary()["edgarish"]
    assert summary.done == sum(len(w) for w in phase.writes)
    assert summary.remaining > 0
    assert bstate.in_flight("edgarish") == []

    # the next run picks up where it stopped
    phase.on_write = None
    runner, bstate = _runner(state, phase)
    assert runner.run().stopped == "finished"
    assert bstate.summary()["edgarish"].done == 6


def test_a_stop_before_the_first_phase_writes_nothing(state):
    phase = _Phase(["A", "B"])
    runner, bstate = _runner(state, phase, should_stop=lambda: True)
    report = runner.run()
    assert report.stopped == "stopped"
    assert phase.writes == []


def test_the_write_gate_wraps_every_write(state):
    phase = _Phase(["A", "B", "C"])
    events: list[str] = []

    @contextlib.contextmanager
    def gate() -> Iterator[None]:
        events.append("enter")
        yield
        events.append("exit")

    phase.on_write = lambda keys: events.append("write")
    runner, _ = _runner(state, phase, write_gate=gate)
    assert runner.run().stopped == "finished"
    assert events == ["enter", "write", "exit"] * len(phase.writes)


def test_a_gate_that_refuses_stops_the_run_and_marks_nothing(state):
    phase = _Phase(["A", "B", "C"])

    @contextlib.contextmanager
    def gate() -> Iterator[None]:
        raise StopRun("the server is shutting down")
        yield  # pragma: no cover

    runner, bstate = _runner(state, phase, write_gate=gate)
    report = runner.run()
    assert report.stopped == "stopped"
    assert "shutting down" in report.detail
    assert phase.writes == []
    assert bstate.in_flight("edgarish") == []
    summary = bstate.summary()["edgarish"]
    # no attempt is counted against a unit the gate refused
    assert (summary.done, summary.failed, summary.retry) == (0, 0, 0)


def test_a_stop_request_wakes_a_wait_for_retries(state):
    """Waiting for retries sleeps in naps; a stop request ends the wait."""

    class _Fails(_Phase):
        def write(self, ctx, fetched):
            raise ValueError("bad row")

    phase = _Fails(["A"])
    now = {"t": NOW}
    naps: list[float] = []
    stop = {"now": False}

    def sleep(seconds: float) -> None:
        naps.append(seconds)
        now["t"] += timedelta(seconds=seconds)
        stop["now"] = True  # the request arrives during the first nap

    bstate = BackfillState(state, clock=lambda: now["t"])
    ctx = BackfillContext(
        source=None,  # type: ignore[arg-type]
        lake=None,  # type: ignore[arg-type]
        state=bstate,
        settings=BackfillSettings(network_threads=1, retry_backoff_minutes=600),
        make_pipeline=lambda source: None,  # type: ignore[arg-type,return-value]
        clock=lambda: now["t"],
    )
    budget = CallBudget(daily_budget=1000, requests_per_minute=60_000, clock=lambda: now["t"])
    runner = BackfillRunner(
        ctx,
        [phase],
        budget,
        until_budget=False,
        clock=lambda: now["t"],
        sleep=sleep,
        should_stop=lambda: stop["now"],
    )
    report = runner.run()
    assert report.stopped == "stopped"
    assert len(naps) == 1


def test_the_heartbeat_beats_while_a_slow_fetch_is_awaited(state, monkeypatch):
    """Waiting on a fetch thread never goes silent: the runner waits in
    slices and beats the heartbeat with what it waits for."""
    from stonks.ingest.backfill import runner as runner_mod

    monkeypatch.setattr(runner_mod, "_BEAT_SECONDS", 0.01)
    release = threading.Event()

    class _Slow(_Phase):
        def fetch(self, ctx, unit):
            assert release.wait(10)
            return unit.key

    beats: list[str] = []

    def beat(detail: str) -> None:
        beats.append(detail)
        if sum("fetching" in b for b in beats) >= 3:
            release.set()

    runner, bstate = _runner(state, _Slow(["A"]), heartbeat=beat)
    assert runner.run().stopped == "finished"
    assert sum("fetching" in b for b in beats) >= 3
    assert any("storing" in b for b in beats)
    assert bstate.summary()["edgarish"].done == 1


def test_a_stop_request_is_seen_while_a_fetch_hangs(state, monkeypatch):
    """A fetch that hangs (a vendor call that never answers) cannot hold a
    pause: past the stop grace the run ends with nothing written."""
    from stonks.ingest.backfill import runner as runner_mod

    monkeypatch.setattr(runner_mod, "_BEAT_SECONDS", 0.01)
    monkeypatch.setattr(runner_mod, "_STOP_GRACE_SECONDS", 0.05)
    hang = threading.Event()

    class _Hangs(_Phase):
        def fetch(self, ctx, unit):
            hang.wait(10)
            return unit.key

    stop = {"now": False}

    def beat(detail: str) -> None:
        if "fetching" in detail:
            stop["now"] = True

    phase = _Hangs(["A"])
    runner, bstate = _runner(state, phase, heartbeat=beat, should_stop=lambda: stop["now"])
    try:
        report = runner.run()
    finally:
        hang.set()
    assert report.stopped == "stopped"
    assert "fetch" in report.detail
    assert phase.writes == []
    assert bstate.in_flight("edgarish") == []
    summary = bstate.summary()["edgarish"]
    assert (summary.done, summary.failed, summary.retry) == (0, 0, 0)


# ---- the disk guard and the pulse (REQ-DATA-BF-13, REQ-DATA-BF-15) ----------------------


class _Pulse:
    def __init__(self) -> None:
        self.moves = 0
        self.waits: list[datetime] = []

    def moved(self) -> None:
        self.moves += 1

    def waiting(self, until: datetime) -> None:
        self.waits.append(until)


def test_a_full_disk_ends_the_run_after_the_batch_in_flight(state):
    phase = _Phase(["A", "B", "C", "D", "E", "F"])
    low: dict[str, str | None] = {"why": None}
    phase.on_write = lambda keys: low.update(why="10.0 GB free")
    runner, bstate = _runner(state, phase, low_disk=lambda: low["why"])
    report = runner.run()
    assert (report.stopped, report.detail) == ("disk", "10.0 GB free")
    summary = bstate.summary()["edgarish"]
    assert 0 < summary.done == sum(len(w) for w in phase.writes) < 6
    assert bstate.in_flight("edgarish") == []


def test_a_full_disk_at_the_start_fetches_nothing(state):
    phase = _Phase(["A"])
    runner, _ = _runner(state, phase, low_disk=lambda: "full")
    assert runner.run().stopped == "disk"
    assert phase.writes == []


def test_a_pause_by_a_person_wins_over_a_full_disk(state):
    runner, _ = _runner(state, _Phase(["A"]), low_disk=lambda: "full", should_stop=lambda: True)
    assert runner.run().stopped == "stopped"


def test_a_disk_that_cannot_be_asked_does_not_stop_the_run(state):
    def broken() -> str | None:
        raise OSError("no such volume")

    runner, _ = _runner(state, _Phase(["A"]), low_disk=broken)
    assert runner.run().stopped == "finished"


def test_the_pulse_moves_with_every_stored_unit_and_not_with_a_beat(state):
    phase = _Phase(["A", "B", "C"])
    pulse = _Pulse()
    runner, _ = _runner(state, phase, pulse=pulse)
    runner._beat("fetching, for a long time")
    assert pulse.moves == 0
    runner.run()
    assert pulse.moves == 1 + 3  # the listing, then each unit


def test_retries_of_a_phase_that_cannot_run_do_not_spin_the_run(state):
    """Failed units given new attempts are due at once. A phase that is not
    set up (EDGAR without a user agent) must not keep the run awake."""

    class _NotReady(_Phase):
        def ready(self, ctx: BackfillContext) -> str | None:
            return "not set up"

    phase = _NotReady(["A"])
    runner, bstate = _runner(state, phase)
    bstate.add_units("edgarish", [UnitSpec("A")])
    unit = bstate.next_units("edgarish", 1)[0]
    bstate.mark_failure(unit, error="x", calls=0, max_attempts=1, backoff=timedelta(0))
    bstate.retry_failed()
    assert runner.run().stopped == "finished"
