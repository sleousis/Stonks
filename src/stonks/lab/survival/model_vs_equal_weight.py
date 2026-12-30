"""A trained ranking model against the plain average of its own factors
(REQ-LEAD-RANK-19, P15).

A model that combines many factors has to earn its place against the
simplest way to combine them: give each factor the same weight. The test
backtests the fitted strategy and its ``equal_weight_baseline()`` on the
same window, universe, dates and costs, and reports both yearly returns
and Sharpe ratios. It passes when the model's yearly return after costs is
higher, and its notes say in words when it is not.

The runner adds this test to every run of a strategy that offers an
``equal_weight_baseline()`` (the learning ranker), whatever preset was
asked for. A strategy without one passes as ``n/a``. The baseline is fixed,
never tuned, so it adds no trial.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from stonks.core.protocols import Strategy, SurvivalReport
from stonks.lab.backtesting import run_backtest
from stonks.lab.parallel import run_tasks

__all__ = ["ModelVsEqualWeightTest"]

_WINDOWS = ("val", "full")


def has_equal_weight_baseline(strategy: Any) -> bool:
    return callable(getattr(strategy, "equal_weight_baseline", None))


class ModelVsEqualWeightTest:
    id = "model_vs_equal_weight"

    option_help: ClassVar[dict[str, str]] = {
        "window": "Which data to test on: val is the held-out window, full is all of it.",
    }

    def __init__(self, window: Literal["val", "full"] = "val") -> None:
        if window not in _WINDOWS:
            raise ValueError(f"window must be one of {_WINDOWS}, got {window!r}")
        self._window = window

    def run(self, strategy: Strategy, context: Any) -> SurvivalReport:
        if not has_equal_weight_baseline(strategy):
            return SurvivalReport(self.id, True, {}, "n/a: the strategy has no trained model")
        baseline = strategy.equal_weight_baseline()  # type: ignore[attr-defined]
        window = context.val_window if self._window == "val" else context.full_window
        model, plain = run_tasks(
            lambda _, tested: run_backtest(tested, context, window, benchmark=None),
            [strategy, baseline],
            max_workers=1,
            label="Backtests",
            unit="backtest",
        )
        n = len(getattr(baseline, "feature_names", []) or [])
        metrics = {
            "model_cagr": float(model.cagr),
            "baseline_cagr": float(plain.cagr),
            "excess_cagr": float(model.cagr) - float(plain.cagr),
            "model_sharpe": float(model.sharpe),
            "baseline_sharpe": float(plain.sharpe),
            "factors": float(n),
        }
        beats = float(model.cagr) > float(plain.cagr)
        figures = (
            f"{model.cagr:+.2%} a year against {plain.cagr:+.2%} for the equal-weight "
            f"average of its {n} factors, after the same costs on the same dates"
        )
        notes = (
            f"The model beat the simple average: {figures}."
            if beats
            else f"The model did not beat the simple average of its factors: {figures}. "
            "The simple average is the better choice here."
        )
        return SurvivalReport(self.id, beats, metrics, notes)
