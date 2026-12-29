"""A robustness test that runs several backtests counts them, so its part of
the progress bar moves with the work done (REQ-LAB-PROG-3)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from stonks.core.progress import ProgressTracker, plan, step, tracking
from stonks.lab.survival import crisis, model_vs_equal_weight, period_stability

STEPS = [("load", "Loading data", 1), ("simulate", "Simulating", 8), ("metrics", "Metrics", 1)]

CONTEXT = SimpleNamespace(
    val_window=(date(2020, 1, 1), date(2020, 12, 31)),
    full_window=(date(2000, 1, 1), date(2025, 1, 1)),
    train_windows=(),
    benchmark="SPY.US",
)


class _Model:
    feature_names = ("a", "b")

    def equal_weight_baseline(self):
        return self


@pytest.mark.parametrize(
    ("module", "test", "runs"),
    [
        (period_stability, period_stability.PeriodStabilityTest(n_windows=4), 4),
        (crisis, crisis.CrisisTest(), len(crisis.CRISIS_WINDOWS)),
        (model_vs_equal_weight, model_vs_equal_weight.ModelVsEqualWeightTest(), 2),
    ],
    ids=["period_stability", "crisis", "model_vs_equal_weight"],
)
def test_each_backtest_of_a_test_moves_the_bar_by_its_share(monkeypatch, module, test, runs):
    tracker = ProgressTracker()
    tracker.start()
    at_start: list[float] = []

    def backtest(*_args, **_kwargs):
        """The steps the engine opens, once per backtest."""
        plan(STEPS)
        at_start.append(tracker.snapshot()["fraction"])
        for key, label, weight in STEPS:
            with step(key, label, weight=weight):
                pass
        return SimpleNamespace(sharpe=1.0, cagr=0.1, equity_curve=[], max_drawdown=0.0)

    monkeypatch.setattr(module, "run_backtest", backtest)
    monkeypatch.setattr(period_stability, "scoring_window", lambda *_: CONTEXT.val_window)
    with tracking(tracker):
        test.run(_Model(), CONTEXT)
    assert at_start == pytest.approx([i / runs for i in range(runs)])
