"""The runner's in-flight guard: a hard crash while a batch is written
leaves the units marked, the next run retries them one at a time, and a
unit that crashes the process twice fails so the run moves past it.
No network, no lake: the crash is simulated by a write that never returns
through the runner (the marker is left as a dead process leaves it)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

import duckdb
import pytest

from stonks.ingest.backfill.base import BackfillContext, BackfillPhase, Outcome
from stonks.ingest.backfill.budget import CallBudget
from stonks.ingest.backfill.runner import BackfillRunner
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import BackfillState, Unit, UnitSpec

NOW = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


class _ProcessDied(BaseException):
    """Stands in for a native abort: nothing after it runs in the runner."""


class _PoisonPhase(BackfillPhase):
    """Writing a batch that holds ``poison`` kills the process."""

    phase_id = "edgarish"
    order = 1
    title = "Edgar-like"
    batch_size = 4
    metered = False

    def __init__(self, keys: list[str], poison: str | None) -> None:
        self._keys = keys
        self.poison = poison
        self.writes: list[list[str]] = []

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
        if self.poison in keys:
            raise _ProcessDied
        return {k: Outcome(rows=1) for k in keys}


def _run(state, phase: _PoisonPhase) -> tuple[BackfillRunner, BackfillState]:
    bstate = BackfillState(state, clock=lambda: NOW)
    ctx = BackfillContext(
        source=None,  # type: ignore[arg-type]
        lake=None,  # type: ignore[arg-type]
        state=bstate,
        settings=BackfillSettings(network_threads=2),
        make_pipeline=lambda source: None,  # type: ignore[arg-type,return-value]
        clock=lambda: NOW,
    )
    budget = CallBudget(daily_budget=1000, requests_per_minute=60_000, clock=lambda: NOW)
    runner = BackfillRunner(
        ctx, [phase], budget, until_budget=True, clock=lambda: NOW, sleep=lambda s: None
    )
    return runner, bstate


def _crash_run(state, phase: _PoisonPhase) -> BackfillState:
    runner, bstate = _run(state, phase)
    with pytest.raises(_ProcessDied):
        runner.run()
    return bstate


def test_a_crash_leaves_the_batch_marked_in_flight(state):
    phase = _PoisonPhase(["A", "B", "C", "D"], poison="C")
    bstate = _crash_run(state, phase)
    assert sorted(bstate.in_flight("edgarish")) == ["A", "B", "C", "D"]


def test_the_next_runs_isolate_the_poison_unit_and_move_past_it(state):
    phase = _PoisonPhase(["A", "B", "C", "D", "E"], poison="C")
    _crash_run(state, phase)  # first crash: the whole batch is in flight
    phase.writes.clear()

    # second run: the crashed units are written one at a time; C crashes alone
    bstate = _crash_run(state, phase)
    assert ["C"] in phase.writes
    assert all(len(w) == 1 for w in phase.writes)
    assert bstate.in_flight("edgarish") == ["C"]

    # third run: C crashed twice, so it fails and every other unit is stored
    phase.writes.clear()
    runner, bstate = _run(state, phase)
    report = runner.run()
    assert report.stopped == "finished"
    assert report.units_failed == 1
    summary = bstate.summary()["edgarish"]
    assert (summary.done, summary.failed, summary.remaining) == (4, 1, 0)
    assert all("C" not in w for w in phase.writes)

    # `stonks ingest backfill retry` makes it runnable again
    phase.poison = None
    assert bstate.retry_failed(["edgarish"]) == 1
    runner, bstate = _run(state, phase)
    runner.run()
    assert bstate.summary()["edgarish"].done == 5


def test_a_clean_run_leaves_no_marker(state):
    phase = _PoisonPhase(["A", "B", "C"], poison=None)
    runner, bstate = _run(state, phase)
    runner.run()
    assert bstate.in_flight("edgarish") == []
    assert bstate.summary()["edgarish"].done == 3


def test_a_write_that_raises_clears_the_marker(state):
    class _Raises(_PoisonPhase):
        def write(self, ctx, fetched):
            raise ValueError("bad row")

    phase = _Raises(["A"], poison=None)
    runner, bstate = _run(state, phase)
    runner.run()
    assert bstate.in_flight("edgarish") == []


def test_a_write_that_lost_the_lake_ends_the_run_like_a_crash(state):
    """No later unit can be stored on that connection, and while it is open
    the app cannot open the lake again. The units stay for the next run."""

    class _LosesTheLake(_PoisonPhase):
        def write(self, ctx, fetched):
            keys = [unit.key for unit, _ in fetched]
            self.writes.append(keys)
            if self.poison is not None:
                raise duckdb.FatalException("FATAL Error: Failed to create checkpoint")
            return {k: Outcome(rows=1) for k in keys}

    phase = _LosesTheLake(["A", "B", "C", "D", "E"], poison="C")
    runner, bstate = _run(state, phase)
    with pytest.raises(duckdb.FatalException):
        runner.run()
    assert phase.writes == [["A", "B", "C", "D"]]  # nothing more was tried
    assert bstate.summary()["edgarish"].failed == 0
    assert sorted(bstate.in_flight("edgarish")) == ["A", "B", "C", "D"]

    phase.poison = None
    runner, bstate = _run(state, phase)
    assert runner.run().stopped == "finished"
    assert bstate.summary()["edgarish"].done == 5
