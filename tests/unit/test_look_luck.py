"""The luck bar of a strategy with one setting (REQ-FLOW-HONEST-4, -17)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from stonks.core.protocols import SurvivalReport, survived
from stonks.lab.survival.deflated_sharpe import DeflatedSharpeTest, look_variance
from stonks.lab.trials import LabRunContext, LineageEvidence, LookSeries


def _noise(seed: int, n: int = 250, mean: float = 0.0008) -> np.ndarray:
    return np.random.default_rng(seed).normal(mean, 0.01, n)


def _judge(returns, looks: int, series=(), **ctx):
    test = DeflatedSharpeTest()
    test.bind_run(
        LabRunContext(
            setup=SimpleNamespace(),  # type: ignore[arg-type]
            run_id="r",
            ledger=None,
            trials=[],
            trial_matrix=None,
            n_trials_run=1,
            n_trials_class=500,  # other people's rules: not this one's luck
            one_setting=True,
            lineage=LineageEvidence(n_before=looks - 1, series=tuple(series)),
            **ctx,
        )
    )
    return test.evaluate(returns)


def test_the_same_returns_after_45_looks_score_lower_than_after_one():
    returns = _noise(1)
    once, often = _judge(returns, 1), _judge(returns, 45)
    assert (once.metrics["n_trials"], often.metrics["n_trials"]) == (1, 45)
    assert often.metrics["dsr"] < once.metrics["dsr"]
    # few series kept: the spread pure noise has
    assert often.metrics["var_sr"] == pytest.approx(1 / returns.size)


def test_the_spread_of_what_was_shown_counts_from_eight_series():
    returns = _noise(1)
    looks = [LookSeries(_noise(s, mean=0.001 * (s % 3))) for s in range(2, 46)]
    report = _judge(returns, 45, looks)
    assert report.metrics["n_series"] == 45
    assert report.metrics["var_sr"] != pytest.approx(1 / returns.size)
    assert report.metrics["dsr"] < _judge(returns, 1).metrics["dsr"]


def test_copies_of_one_series_are_one_series():
    same = [LookSeries(_noise(1) * k) for k in (1.0, 1.0, 2.0, 3.0)] * 3
    var, distinct = look_variance(same, n_bars=250, per_year=252)
    assert (var, distinct) == (1 / 250, 1)


def test_sharpes_of_other_bar_sizes_are_compared_per_year():
    looks = [LookSeries(_noise(s)) for s in range(10)]
    daily, _ = look_variance(looks, n_bars=250, per_year=252)
    hourly, _ = look_variance(looks, n_bars=250, per_year=252 * 7)
    assert hourly == pytest.approx(daily / 7)


def test_a_research_familys_trials_still_count():
    report = _judge(_noise(1), 2, n_trials_family=60, family="f")
    assert report.metrics["n_trials"] == 60


def test_flat_returns_are_not_enough_data():
    report = _judge(np.zeros(100), 1)
    assert not report.passed and "never moved" in report.notes


def test_not_needed_neither_passes_nor_fails():
    ok = SurvivalReport("a", True, {})
    bad = SurvivalReport("b", False, {})
    skip = SurvivalReport("c", True, {}, not_needed=True)
    assert survived([ok, skip]) and not survived([bad, skip])
    assert not survived([skip]) and not survived([])
