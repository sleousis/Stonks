"""Finished trials survive a restart (REQ-OPS-CD-49): TrialMemory keeps them
by params and seed, and run_tasks takes known results instead of running."""

from __future__ import annotations

import os
import time

import numpy as np
import pytest

from stonks.core.protocols import TrialOutcome
from stonks.lab.parallel import run_tasks
from stonks.lab.trial_memory import TrialMemory, same_search


def _outcome(x: int, score: float = 1.0) -> TrialOutcome:
    return TrialOutcome(
        params={"x": x, "name": "a"},
        score=score,
        returns=np.array([0.1, 0.2]),
        index=np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[us]"),
        metrics={"cagr": 0.5},
        n_trades=3,
    )


def test_saved_trials_come_back_by_params_and_seed(tmp_path):
    memory = TrialMemory()
    memory.keep(_outcome(1, score=2.5), 11)
    memory.keep(TrialOutcome.failed({"x": 2}, "no data"), 12)
    memory.save(tmp_path, "run1")

    loaded = TrialMemory()
    assert loaded.load(tmp_path, "run1") == 2
    reused: list[tuple[list[TrialOutcome], list[int | None]]] = []
    loaded.on_reuse = lambda outcomes, seeds: reused.append((list(outcomes), list(seeds)))
    # the same params under another seed is another trial
    known = loaded.known([{"name": "a", "x": 1}, {"x": 2}, {"x": 1, "name": "a"}], [11, 12, 13])
    assert sorted(known) == [0, 1]
    assert known[0].score == 2.5
    assert known[0].n_trades == 3
    assert known[0].metrics == {"cagr": 0.5}
    np.testing.assert_array_equal(known[0].returns, np.array([0.1, 0.2]))
    np.testing.assert_array_equal(known[0].index, _outcome(1).index)
    assert known[1].status == "failed" and known[1].error == "no data"
    assert reused[0][1] == [11, 12]


def test_a_trial_that_fails_while_the_run_stops_runs_again():
    stopping = False
    memory = TrialMemory(lambda: stopping)
    memory.keep(TrialOutcome.failed({"x": 1}, "real"), 1)
    stopping = True
    memory.keep(TrialOutcome.failed({"x": 2}, "interrupted"), 2)
    memory.keep(_outcome(3), 3)
    assert len(memory) == 2


def test_an_unreadable_file_only_costs_the_trials_again(tmp_path):
    TrialMemory.path(tmp_path, "run1").write_bytes(b"not a file")
    memory = TrialMemory()
    assert memory.load(tmp_path, "run1") == 0
    assert memory.load(tmp_path, "missing") == 0


def test_forgotten_and_old_files_are_removed(tmp_path):
    memory = TrialMemory()
    memory.keep(_outcome(1), 1)
    memory.save(tmp_path, "old")
    month = time.time() - 31 * 24 * 3600
    os.utime(TrialMemory.path(tmp_path, "old"), (month, month))
    memory.save(tmp_path, "new")
    assert not TrialMemory.path(tmp_path, "old").exists()
    TrialMemory.forget(tmp_path, "new")
    TrialMemory.forget(tmp_path, "new")
    assert list(tmp_path.iterdir()) == []


def test_scores_hold_only_for_the_same_data_and_search():
    manifest = {"data_fingerprint": "f1", "dataset": {"a": (1, 2)}, "recipe": {"b": 1}}
    # the stored one went through JSON, and new code does not count
    assert same_search({**manifest, "dataset": {"a": [1, 2]}, "source_hash": "x"}, manifest)
    assert not same_search({**manifest, "data_fingerprint": "f2"}, manifest)
    assert not same_search({**manifest, "recipe": {"b": 2}}, manifest)
    assert not same_search({**manifest, "data_fingerprint": None}, manifest)


# ---- run_tasks with known results ---------------------------------------------------------


def _double(state: object, task: int) -> int:
    return task * 2


def _seeded(state: object, task: int) -> float:
    return float(np.random.default_rng(np.random.randint(1 << 30)).random())


def _slow(state: object, task: int) -> int:
    time.sleep(0.05 * task)
    return task


@pytest.mark.parametrize("workers", [1, 2])
def test_known_results_are_not_run_and_keep_their_place(workers):
    ran: list[int] = []
    out = run_tasks(
        _double,
        [1, 2, 3, 4],
        max_workers=workers,
        on_result=lambda i, _: ran.append(i),
        done={1: 100, 3: 300},
    )
    assert out == [2, 100, 6, 300]
    assert ran == [0, 2]


def test_the_tasks_left_keep_their_own_seed():
    whole = run_tasks(_seeded, [0, 1, 2], max_workers=1, root_seed=7)
    rest = run_tasks(_seeded, [0, 1, 2], max_workers=1, root_seed=7, done={0: whole[0]})
    assert rest == whole


def test_all_known_runs_nothing():
    assert run_tasks(_double, [1, 2], max_workers=2, done={0: 5, 1: 6}) == [5, 6]


def test_a_stopped_pool_reports_the_tasks_its_workers_finished():
    kept: list[int] = []

    class Stop(BaseException):
        pass

    def checkpoint() -> None:  # it also runs while the workers start
        if len(kept) >= 2:
            raise Stop

    with pytest.raises(Stop):
        run_tasks(
            _slow,
            [1, 2, 1, 1, 1, 1],
            max_workers=2,
            checkpoint=checkpoint,
            on_result=lambda i, _: kept.append(i),
        )
    assert kept[:2] == [0, 1]
    assert kept == sorted(set(kept))
