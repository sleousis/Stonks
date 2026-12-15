"""Grid search over the tunable part of a parameter space.

Exhaustive when the grid fits in the budget; otherwise a seeded uniform
sample of distinct grid points (so every axis is explored, not just the
corner that ``itertools.product`` would visit first), and the tuner's
``search_note`` says so. With ``oversize = "refuse"`` such a grid is refused
before any trial runs instead (REQ-LAB-TUNE-10): ``refusal`` gives the
reason, so the app can refuse the request before it is queued.

Candidates are fixed up front, then evaluated through the
``lab.parallel`` pool (see ``lab.tuning.base.evaluate_candidates``); the
result is identical for any worker count.
"""

from __future__ import annotations

import random
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.core.params import ParamSpace
from stonks.core.protocols import Objective, Strategy, TunerResult
from stonks.lab.dataset import LabDataset
from stonks.lab.parallel import ParallelSettings
from stonks.lab.tuning.base import (
    best_of,
    evaluate_candidates,
    expand_grid,
    expect_trials,
    grid_axes,
    grid_size_of,
    merge_with_defaults,
    sample_grid,
)
from stonks.lab.tuning.registry import register_tuner
from stonks.logging import get_logger

_log = get_logger("stonks.lab.tuning.grid")

#: What a grid larger than the budget does: run a seeded sample of it, or
#: refuse the run.
Oversize = Literal["sample", "refuse"]


class GridTooLarge(ValueError):
    """The grid has more settings than the budget and the tuner refuses it."""


@register_tuner("grid")
class GridTuner:
    """Grid search.

    Every point of a grid with ``grid_size`` points per numeric axis, or a
    seeded sample of distinct points when the grid is larger than the
    budget."""

    class Options(BaseModel):
        model_config = ConfigDict(extra="forbid")

        #: Points per numeric axis.
        grid_size: int = Field(default=5, ge=1, le=50)
        #: A grid with more settings than the budget: ``sample`` tries a
        #: seeded sample of the budget's size, ``refuse`` stops the run
        #: before any trial.
        oversize: Oversize = "sample"

    def __init__(
        self,
        grid_size: int = 5,
        seed: int = 0,
        parallel: ParallelSettings | None = None,
        oversize: Oversize = "sample",
    ) -> None:
        self._grid_size = grid_size
        self._oversize: Oversize = oversize
        #: What the last search did with a grid larger than the budget, in
        #: plain words, ``None`` when it tried the whole grid.
        self.search_note: str | None = None
        #: Picks the sample when the grid is larger than the budget, and
        #: roots the per-trial seeds.
        self._seed = seed
        #: Default: every core (``ParallelSettings()``).
        self._parallel = parallel or ParallelSettings()

    def refusal(self, param_space: ParamSpace, budget: int) -> str | None:
        """Why this tuner refuses ``param_space`` at ``budget``, or ``None``
        when it runs it (it always does in ``sample`` mode)."""
        total = grid_size_of(grid_axes(param_space, self._grid_size))
        if self._oversize != "refuse" or total <= budget:
            return None
        return (
            f"the grid has {total} settings, more than the budget of {budget}: "
            "raise the budget, lower grid_size, or let the grid be sampled"
        )

    def tune(
        self,
        strategy_cls: type[Strategy],
        param_space: ParamSpace,
        objective: Objective,
        dataset: LabDataset,
        budget: int,
    ) -> TunerResult:
        axes = grid_axes(param_space, self._grid_size)
        total = grid_size_of(axes)
        self.search_note = None
        reason = self.refusal(param_space, budget)
        if reason is not None:
            raise GridTooLarge(reason)
        if total > budget:
            _log.warning(
                "grid.truncated",
                grid_points=total,
                budget=budget,
                seed=self._seed,
            )
            self.search_note = (
                f"The grid has {total} settings, more than the budget of {budget}, "
                f"so the search tried a seeded sample of {budget} of them."
            )
            candidates = sample_grid(axes, budget, random.Random(self._seed))
        else:
            candidates = list(expand_grid(param_space, self._grid_size))
        expect_trials(len(candidates))  # a grid smaller than the budget
        trials = evaluate_candidates(
            strategy_cls,
            [merge_with_defaults(c, param_space) for c in candidates],
            objective,
            dataset,
            parallel=self._parallel,
            root_seed=self._seed,
            log_prefix="grid",
        )
        best_params, best_score = best_of(trials, objective.direction, param_space)
        return TunerResult(
            best_params=best_params,
            best_score=best_score,
            history=[(t.params, t.score) for t in trials],
            trials=trials,
        )
