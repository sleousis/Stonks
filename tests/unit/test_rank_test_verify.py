"""Comparing a stored rank test's figures with a rerun (REQ-LEAD-RANK-10)."""

from __future__ import annotations

import math

import pytest

from stonks.lab.rank_test_verify import compare_figures, rank_test_figures


def _period(name: str, yearly: float, turnover: float = 1.0, costs: float = 0.01) -> dict:
    return {
        "period": name,
        "start": "2025-09-01",
        "end": "2026-03-31",
        "yearly_return": yearly,
        "excess_universe": 0.0,
        "excess_benchmark": None,
        "names": 2.0,
        "turnover": turnover,
        "costs": costs,
    }


def _result(top: float = 0.2, spread: float = 0.15) -> dict:
    return {
        "status": "ok",
        "n_buckets": 2,
        "n_decisions": 12,
        "buckets": [
            {"bucket": 1, "periods": [_period("whole", 0.05)]},
            {"bucket": 2, "periods": [_period("whole", top)]},
        ],
        "universe": [_period("whole", 0.1)],
        "spread": {"whole": spread},
    }


def test_the_figures_are_named_per_bucket_and_period():
    figures = rank_test_figures(_result())
    assert figures["spread.whole"] == 0.15
    assert figures["bucket 2.whole.yearly_return"] == 0.2
    assert figures["bucket 1.whole.turnover"] == 1.0
    assert figures["bucket 1.whole.cost"] == 0.01  # the name runs were stored under
    assert figures["universe.whole.yearly_return"] == 0.1
    assert figures["decisions"] == 12


def test_the_same_figures_have_no_drift():
    figures = rank_test_figures(_result())
    assert compare_figures(figures, dict(figures)) == []


def test_a_changed_figure_is_named_with_its_size():
    before = rank_test_figures(_result())
    after = rank_test_figures(_result(top=0.23, spread=0.18))
    drifts = {d.name: d for d in compare_figures(before, after)}
    assert set(drifts) == {"bucket 2.whole.yearly_return", "spread.whole"}
    assert drifts["spread.whole"].change == pytest.approx(0.03)
    assert drifts["spread.whole"].stored == 0.15 and drifts["spread.whole"].current == 0.18


def test_float_noise_under_the_tolerance_is_not_drift():
    before = rank_test_figures(_result())
    after = rank_test_figures(_result(spread=0.15 + 1e-13))
    assert compare_figures(before, after, tolerance=1e-9) == []


def test_a_figure_that_appears_or_vanishes_is_drift_of_unknown_size():
    before = rank_test_figures(_result())
    after = dict(before)
    after["spread.whole"] = None
    [drift] = compare_figures(before, after)
    assert drift.name == "spread.whole" and drift.current is None
    assert math.isinf(drift.change)
