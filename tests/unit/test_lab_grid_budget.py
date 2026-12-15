"""REQ-LAB-TUNE-10: a grid larger than the budget is either sampled, and the
run says so, or refused before any trial runs."""

from __future__ import annotations

from typing import Literal

import pytest

from stonks.core.params import ParameterSpec
from stonks.lab.tuning.grid import GridTooLarge, GridTuner
from stonks.lab.tuning.registry import build_tuner
from stonks.strategies.base import BaseStrategy


class _Two(BaseStrategy):
    id = "two_axes_fake"

    @classmethod
    def parameter_spec(cls):
        return [
            ParameterSpec(name="a", kind="int", default=0, bounds=(0, 9)),
            ParameterSpec(name="b", kind="int", default=0, bounds=(0, 9)),
        ]

    def estimate_return(self, ticker, as_of, lake):  # pragma: no cover - unused
        return None

    def decide(self, my_picks, portfolio, prices, as_of):  # pragma: no cover - unused
        return []


class _Objective:
    name = "fake"
    direction: Literal["maximize", "minimize"] = "maximize"

    def score(self, strategy, dataset) -> float:
        return float(strategy.params["a"] + strategy.params["b"])


def _tune(tuner: GridTuner, budget: int):
    return tuner.tune(_Two, _Two.parameter_spec(), _Objective(), object(), budget)


def test_a_grid_larger_than_the_budget_is_sampled_and_says_so():
    tuner = GridTuner(grid_size=5)
    result = _tune(tuner, 4)
    assert len(result.history) == 4
    note = tuner.search_note
    assert note is not None
    assert "25" in note and "4" in note and "sample" in note


def test_a_grid_that_fits_the_budget_runs_whole_with_no_note():
    tuner = GridTuner(grid_size=2)
    result = _tune(tuner, 10)
    assert len(result.history) == 4
    assert tuner.search_note is None
    assert tuner.refusal(_Two.parameter_spec(), 10) is None


def test_refuse_mode_names_the_grid_and_the_budget_before_any_trial():
    tuner = GridTuner(grid_size=5, oversize="refuse")
    reason = tuner.refusal(_Two.parameter_spec(), 4)
    assert reason is not None and "25" in reason and "4" in reason
    with pytest.raises(GridTooLarge, match="25"):
        _tune(tuner, 4)


def test_sample_mode_never_refuses():
    assert GridTuner(grid_size=5).refusal(_Two.parameter_spec(), 4) is None


def test_the_registry_passes_the_oversize_option():
    tuner = build_tuner("grid", {"grid_size": 5, "oversize": "refuse"})
    assert isinstance(tuner, GridTuner)
    assert tuner.refusal(_Two.parameter_spec(), 4) is not None


def test_the_app_refuses_an_oversized_grid_before_it_is_queued():
    from stonks.app.errors import ValidationError
    from stonks.app.lab import LabRunOptions, check_search_size

    refuse = LabRunOptions(
        tuner="grid", tuner_options={"grid_size": 5, "oversize": "refuse"}, budget=4
    )
    with pytest.raises(ValidationError, match="25 settings"):
        check_search_size(_Two, refuse, None)
    # one axis pinned: 5 settings still exceed 4, a budget of 5 fits
    with pytest.raises(ValidationError, match="5 settings"):
        check_search_size(_Two, refuse, {"a": 1})
    check_search_size(_Two, refuse.model_copy(update={"budget": 5}), {"a": 1})
    sample = LabRunOptions(tuner="grid", tuner_options={"grid_size": 5}, budget=4)
    check_search_size(_Two, sample, None)
