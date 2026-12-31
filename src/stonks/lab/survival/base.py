"""Survival-suite scaffolding. SurvivalTest is defined in core.protocols as a
structural Protocol; this module just holds the composition helper."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from stonks.core.cancel import checkpoint
from stonks.core.progress import step
from stonks.core.protocols import (
    NOT_RUN_NOTE,
    Objective,
    Strategy,
    SurvivalReport,
    SurvivalTest,
    Tuner,
)
from stonks.core.resources import WorkersLost
from stonks.lab.tuning.base import fixed_params_of
from stonks.logging import get_logger

_log = get_logger("stonks.lab.survival")


#: What people read for each built-in test while a lab run shows its
#: progress. A test may set ``progress_label`` itself; an unknown id falls
#: back to its words ("my_test" -> "My test").
TEST_LABELS: dict[str, str] = {
    "benchmark_relative": "Benchmark test",
    "capacity": "Room to grow",
    "cost_stress": "Cost stress test",
    "cpcv": "Combinatorial cross-validation",
    "crisis": "Crisis windows test",
    "cross_instrument": "Cross-instrument test",
    "data_snooping": "Data snooping test",
    "deflated_sharpe": "Deflated Sharpe test",
    "drift": "Drift test",
    "event_study": "Event study",
    "forecast_skill": "Forecast skill test",
    "lookahead": "Look-ahead check",
    "mc_trades": "Monte Carlo trades test",
    "model_vs_equal_weight": "Model against the plain average",
    "mcpt": "Permutation test",
    "oos": "Out-of-sample test",
    "pbo": "Overfitting probability test",
    "period_stability": "Period stability test",
    "perturbation": "Perturbation test",
    "plateau": "Plateau test",
    "pool_correlation": "Pool correlation test",
    "rank_gap": "With and without the sell rank",
    "runs_test": "Runs test",
    "signal_ic": "Signal IC test",
    "stress": "Stress test",
    "vs_random": "Random strategies test",
    "walk_forward": "Walk-forward test",
    "walk_forward_mcpt": "Walk-forward permutation test",
}


def progress_label(test: Any) -> str:
    """The plain name of a test (an instance or a class) for progress."""
    own = getattr(test, "progress_label", None)
    if isinstance(own, str) and own:
        return own
    test_id = str(getattr(test, "id", "") or type(test).__name__)
    return TEST_LABELS.get(test_id) or test_id.replace("_", " ").capitalize()


def progress_weight(test: Any) -> float:
    """A test's share of the suite's progress bar relative to the others:
    its ``progress_weight`` (re-tuning and resampling tests weigh more),
    else 1."""
    weight = getattr(test, "progress_weight", None)
    return float(weight) if isinstance(weight, int | float) and weight > 0 else 1.0


@dataclass(frozen=True)
class TuningSetup:
    """How a survival test re-tunes a strategy: the runner's tuner,
    objective and trial budget. ``LabRunner`` hands its own setup to every
    test exposing ``bind_tuning(setup)`` (walk-forward, re-tuning MCPT)."""

    tuner: Tuner
    objective: Objective
    budget: int
    #: Params the caller pinned for the runner's own tuning. Re-tuning tests
    #: keep them pinned too (on top of the strategy's non-tunable params,
    #: see ``retune_fixed_params``) so they validate the same search.
    fixed_params: Mapping[str, Any] = field(default_factory=dict)

    def retune_fixed_params(self, strategy: Strategy) -> dict[str, Any]:
        """What a re-tune of ``strategy`` must hold fixed: its non-tunable
        params (e.g. a wrapper's inner strategy) plus the pinned ones."""
        return {**fixed_params_of(strategy), **self.fixed_params}


class SurvivalSuite:
    """Runs its tests and returns their reports in the order given.

    A test that leaves a result on the dataset for later tests (it sets the
    class attribute ``publishes_to_dataset = True``, as ``walk_forward``
    does with its stitched OOS report) runs before the others, so a
    consumer such as ``mc_trades`` sees it wherever it is listed.

    A test that raises becomes a failed report whose note starts with
    ``error:`` and the other tests still run (REQ-LAB-RUN-9): a crash never
    passes, and it never loses the other reports. A test whose worker
    processes the system ended for memory did not run: its note says so, and
    it does not pass either. A cancel still stops the suite."""

    def __init__(self, tests: Sequence[SurvivalTest]) -> None:
        self._tests = list(tests)

    def run(self, strategy: Strategy, context: Any) -> list[SurvivalReport]:
        """Each test runs inside its own progress step (key its id, the
        weight its :func:`progress_weight`), all planned up front under one
        "Robustness tests" step, so the bar never jumps when a test starts."""
        order = sorted(
            range(len(self._tests)),
            key=lambda i: not getattr(self._tests[i], "publishes_to_dataset", False),
        )
        keys = _step_keys(self._tests)
        reports: dict[int, SurvivalReport] = {}
        with step("survival", "Robustness tests", weight=44) as suite:
            suite.plan(
                [
                    (keys[i], progress_label(self._tests[i]), progress_weight(self._tests[i]))
                    for i in order
                ]
            )
            for i in order:
                test = self._tests[i]
                try:
                    with step(keys[i], progress_label(test), weight=progress_weight(test)):
                        reports[i] = with_used_options(test.run(strategy, context), test)
                except Exception as exc:
                    checkpoint()  # a cancel that interrupted the test's query stops the suite
                    reports[i] = crashed_report(test, keys[i], exc)
        return [reports[i] for i in range(len(self._tests))]

    @property
    def tests(self) -> list[SurvivalTest]:
        return list(self._tests)


def crashed_report(test: Any, key: str, exc: Exception) -> SurvivalReport:
    """The failed report of a test that raised (REQ-LAB-RUN-9): no metrics,
    and a note that starts with ``error:`` and names the kind of error. The
    message itself goes to the log only, like a crashed run's detail. A test
    the machine had no memory for says that it did not run instead."""
    _log.warning("lab.survival.test_crashed", test=key, error=f"{type(exc).__name__}: {exc}")
    if isinstance(exc, WorkersLost):
        note = f"{NOT_RUN_NOTE} the computer ran short of memory, so there is no answer"
    else:
        note = f"error: the test crashed ({type(exc).__name__}), so it counts as failed"
    report = SurvivalReport(
        test_id=str(getattr(test, "id", "") or key), passed=False, metrics={}, notes=note
    )
    return with_used_options(report, test)


def with_used_options(report: SurvivalReport, test: Any) -> SurvivalReport:
    """``report`` with the options ``test`` was built with
    (``used_options``, set by ``build_survival_test``) when the test did
    not report its own (REQ-LAB-SURV-16)."""
    used = getattr(test, "used_options", None)
    if report.options or not used:
        return report
    return dataclasses.replace(report, options=dict(used))


def _step_keys(tests: Sequence[Any]) -> list[str]:
    """One progress key per test: its id, made unique when a suite lists
    the same test twice."""
    keys: list[str] = []
    for i, test in enumerate(tests):
        key = str(getattr(test, "id", "") or f"test-{i}")
        keys.append(key if key not in keys else f"{key}-{i}")
    return keys
