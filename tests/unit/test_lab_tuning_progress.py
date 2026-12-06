"""Tuning reports live progress (docs/design/live-progress.md, section 4.1):
one "Tuning" step counted in trials up to the budget, each running trial a
child "Trial {i+1}", then "Fitting the best settings"."""

from __future__ import annotations

from datetime import date
from typing import Literal

import pytest

from stonks.core.progress import ProgressTracker, step, tracking
from stonks.lab.dataset import LabDataset
from stonks.lab.parallel import ParallelSettings
from stonks.lab.survival.base import TuningSetup
from stonks.lab.tuning.base import tune_and_fit
from stonks.lab.tuning.grid import GridTuner
from stonks.lab.tuning.random import RandomTuner
from tests.fixtures.parallel_lab import NoisyParamStrategy

_SERIAL = ParallelSettings(max_workers=1)


class _Score:
    name = "score"
    direction: Literal["maximize", "minimize"] = "maximize"

    def score(self, strategy, dataset) -> float:
        return float(strategy.params["a"])


class _Nested:
    """An objective whose every trial runs a small search of its own."""

    name = "nested"
    direction: Literal["maximize", "minimize"] = "maximize"

    def score(self, strategy, dataset) -> float:
        inner = TuningSetup(RandomTuner(seed=1, parallel=_SERIAL), _Score(), budget=2)
        _, tuned = tune_and_fit(NoisyParamStrategy, dataset, inner)
        return float(tuned.best_score)


def _ds() -> LabDataset:
    return LabDataset(lake=None, universe=["X.US"], start=date(2024, 1, 1), end=date(2024, 6, 1))


def _node(doc: dict, *keys: str) -> dict:
    node = doc["root"]
    for key in keys:
        node = next(c for c in node["children"] if c["key"] == key)
    return node


def test_tune_and_fit_counts_trials_then_fits():
    tracker = ProgressTracker()
    tracker.start()
    setup = TuningSetup(RandomTuner(seed=3, parallel=_SERIAL), _Score(), budget=4)
    with tracking(tracker):
        tune_and_fit(NoisyParamStrategy, _ds(), setup)
    doc = tracker.snapshot()
    tuning = _node(doc, "tuning")
    assert (tuning["label"], tuning["unit"], tuning["total"], tuning["done"]) == (
        "Tuning",
        "trial",
        4,
        4,
    )
    assert tuning["status"] == "done"
    assert tuning["children"][-1]["label"] == "Trial 4"
    assert _node(doc, "fit")["status"] == "done"
    assert _node(doc, "fit")["label"] == "Fitting the best settings"


def test_a_grid_smaller_than_the_budget_counts_what_it_runs():
    tracker = ProgressTracker()
    tracker.start()
    setup = TuningSetup(GridTuner(grid_size=2, parallel=_SERIAL), _Score(), budget=50)
    with tracking(tracker):
        _, tuned = tune_and_fit(NoisyParamStrategy, _ds(), setup)
    tuning = _node(tracker.snapshot(), "tuning")
    assert tuning["total"] == len(tuned.trials) == tuning["done"]


def test_a_search_inside_a_trial_reports_under_that_trial(monkeypatch):
    # Keep finished tasks' inner steps so the test can see where they landed.
    monkeypatch.setattr("stonks.core.progress.COLLAPSE_DEPTH", 99)
    tracker = ProgressTracker()
    tracker.start()
    setup = TuningSetup(RandomTuner(seed=3, parallel=_SERIAL), _Nested(), budget=2)
    with tracking(tracker):
        tune_and_fit(NoisyParamStrategy, _ds(), setup)
    doc = tracker.snapshot()
    assert _node(doc, "tuning")["done"] == 2  # the inner trials never count here
    inner = _node(doc, "tuning", "task-1", "tuning")
    assert (inner["total"], inner["done"]) == (2, 2)


def test_without_a_tracker_tuning_is_unchanged():
    setup = TuningSetup(RandomTuner(seed=3, parallel=_SERIAL), _Score(), budget=4)
    _, plain = tune_and_fit(NoisyParamStrategy, _ds(), setup)
    with tracking(ProgressTracker()), step("x", "X"):
        _, tracked = tune_and_fit(NoisyParamStrategy, _ds(), setup)
    assert tracked.history == plain.history


@pytest.mark.parametrize("batch", [2, 3])
def test_optuna_batches_advance_the_same_step(batch):
    pytest.importorskip("optuna")
    from stonks.lab.tuning.optuna import OptunaTuner

    tracker = ProgressTracker()
    tracker.start()
    tuner = OptunaTuner(seed=5, parallel=_SERIAL, sampler="random", batch_size=batch)
    with tracking(tracker):
        tune_and_fit(NoisyParamStrategy, _ds(), TuningSetup(tuner, _Score(), budget=5))
    tuning = _node(tracker.snapshot(), "tuning")
    assert (tuning["total"], tuning["done"]) == (5, 5)
    assert tuning["children"][-1]["label"] == "Trial 5"
