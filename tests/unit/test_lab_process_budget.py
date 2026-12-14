"""The lab's pools never start more worker processes than the configured
cap, over every concurrent run in the process (REQ-LAB-PAR-6)."""

from __future__ import annotations

import pytest

from stonks.lab import parallel
from stonks.lab.parallel import ParallelSettings, ProcessBudget


def test_no_cap_grants_what_is_asked():
    budget = ProcessBudget()
    with budget.reserve(6) as granted:
        assert granted == 6
    assert budget.in_use == 0


def test_concurrent_reservations_never_pass_the_cap():
    budget = ProcessBudget(cap=4)
    with budget.reserve(3) as first:
        assert first == 3 and budget.in_use == 3
        with budget.reserve(3) as second:
            # one process left is not a pool: that run stays in-process
            assert second == 1 and budget.in_use == 3
        with budget.reserve(1) as third:
            assert third == 1
    assert budget.in_use == 0


def test_a_released_reservation_frees_its_processes():
    budget = ProcessBudget(cap=4)
    with budget.reserve(4):
        pass
    with budget.reserve(4) as again:
        assert again == 4


def test_the_cap_comes_from_lab_parallel_settings():
    budget = ProcessBudget()
    budget.configure(ParallelSettings(max_workers=3))
    assert budget.cap == 3
    with pytest.raises(ValueError):
        ProcessBudget(cap=0)


def test_run_tasks_takes_its_pool_size_from_the_budget(monkeypatch):
    budget = ProcessBudget(cap=2)
    monkeypatch.setattr(parallel, "PROCESS_BUDGET", budget)
    seen: list[int] = []

    def fake_planned(workers, *args):
        seen.append(workers)
        return [None] * len(args[1])

    monkeypatch.setattr(parallel, "_run_planned", fake_planned)
    with budget.reserve(2):  # another run holds the whole budget
        parallel.run_tasks(_task, [1, 2, 3], max_workers=4)
    parallel.run_tasks(_task, [1, 2, 3], max_workers=4)
    assert seen == [1, 2]
    assert budget.in_use == 0


def _task(state, t):
    return t
