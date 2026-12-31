"""A trained ranking model shown beside the equal-weight average of its own
factors, on the same dates and costs (REQ-LEAD-RANK-19, P15)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from stonks.lab.catalog import strategy_catalog
from stonks.lab.runner import LabRunner
from stonks.lab.survival import model_vs_equal_weight as mod
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.survival.model_vs_equal_weight import ModelVsEqualWeightTest
from stonks.lab.survival.oos import OutOfSampleTest
from stonks.lab.survival.registry import survival_test_names
from stonks.strategies.examples.learning_ranker import (
    LearningRanker,
    _BlendModel,
    _EqualWeightBlend,
)

FACTORS = "Ref($close, 20)/$close, Std($close/Ref($close, 1)-1, 20)"


def _ranker(**params) -> LearningRanker:
    return LearningRanker({"factors": FACTORS, "top_pct": 0.25} | params)


def test_the_baseline_averages_the_oriented_factor_ranks():
    model = _BlendModel([1, -1])
    x = np.array([[0.4, -0.2], [0.1, np.nan], [np.nan, np.nan]])
    got = model.predict(x)
    assert got[0] == pytest.approx((0.4 + 0.2) / 2)
    assert got[1] == pytest.approx(0.1)
    assert np.isnan(got[2])


def test_the_baseline_is_the_same_strategy_without_training():
    ranker = _ranker(top_pct=0.3, rebalance_months="3,6,9,12")
    baseline = ranker.equal_weight_baseline()
    assert isinstance(baseline, _EqualWeightBlend)
    assert baseline.is_fitted and not ranker.is_fitted
    assert baseline.feature_names == ranker.feature_names
    for key in ("top_pct", "rebalance_months", "universe", "factors"):
        assert baseline.params[key] == ranker.params[key]
    baseline.fit(None)  # nothing to learn, never reads the dataset
    assert "equal_weight_blend" not in strategy_catalog()


def test_the_test_is_registered_and_added_to_every_ranker_run():
    assert "model_vs_equal_weight" in survival_test_names()
    runner = LabRunner.__new__(LabRunner)
    runner._suite = SurvivalSuite([OutOfSampleTest()])
    ids = [t.id for t in runner._suite_for(_ranker()).tests]
    assert ids == ["oos", "model_vs_equal_weight", "capacity"]
    plain = [t.id for t in runner._suite_for(object()).tests]
    assert plain == ["oos"]


def _fake_backtests(monkeypatch, model_cagr: float, baseline_cagr: float) -> list:
    seen: list = []

    def fake(strategy, context, window, lake=None, *, benchmark=None):
        seen.append((type(strategy).__name__, window, benchmark))
        cagr = baseline_cagr if isinstance(strategy, _EqualWeightBlend) else model_cagr
        return SimpleNamespace(cagr=cagr, sharpe=cagr * 5)

    monkeypatch.setattr(mod, "run_backtest", fake)
    return seen


CONTEXT = SimpleNamespace(val_window=("2024-07-01", "2024-12-31"), full_window=("a", "b"))


def test_a_model_that_beats_the_average_passes(monkeypatch):
    seen = _fake_backtests(monkeypatch, 0.12, 0.08)
    report = ModelVsEqualWeightTest().run(_ranker(), CONTEXT)
    assert report.passed
    assert report.metrics["excess_cagr"] == pytest.approx(0.04)
    assert report.notes.startswith("The model beat the simple average")
    # both on the same window
    assert {w for _, w, _ in seen} == {CONTEXT.val_window}
    assert [n for n, _, _ in seen] == ["LearningRanker", "_EqualWeightBlend"]


def test_a_model_that_does_not_beat_it_says_so_in_words(monkeypatch):
    _fake_backtests(monkeypatch, 0.05, 0.08)
    report = ModelVsEqualWeightTest().run(_ranker(), CONTEXT)
    assert not report.passed
    assert "did not beat the simple average of its factors" in report.notes
    assert "2 factors" in report.notes
    assert report.metrics["baseline_cagr"] == pytest.approx(0.08)


def test_a_strategy_without_a_model_is_not_asked():
    report = ModelVsEqualWeightTest().run(object(), CONTEXT)  # type: ignore[arg-type]
    assert report.passed and report.notes.startswith("n/a")
