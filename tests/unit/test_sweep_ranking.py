"""REQ-LAB-SWEEP-4: a sweep ranks its rows by a score adjusted for the number
of strategies tried (deflated Sharpe), with the raw rank beside it."""

from __future__ import annotations

import math

import pytest

from stonks.app.sweep import SweepRow, SweepRowView, rank_rows, row_record
from stonks.stats.sharpe import dsr


def _row(name, score, sharpe=None, bars=250, verdict="fail"):
    validation = (
        {}
        if sharpe is None
        else {
            "sharpe_per_bar": sharpe,
            "n_bars": float(bars),
            "skew": 0.0,
            "kurtosis": 3.0,
            "rho": 0.0,
        }
    )
    return SweepRow(
        strategy=name, ticker=None, verdict=verdict, best_score=score, validation=validation
    )


def test_rows_rank_by_the_deflated_sharpe_and_keep_the_raw_rank_beside_it():
    rows = [
        _row("a", 3.0, sharpe=0.02, bars=40),  # best raw score, short record
        _row("b", 2.0, sharpe=0.08, bars=500),
        _row("c", 1.0, sharpe=0.05, bars=500),
        _row("d", None, verdict="error"),
    ]
    ranked = {r.strategy: r for r in rank_rows(rows, "maximize")}
    assert [ranked[s].raw_rank for s in "abcd"] == [1, 2, 3, None]
    assert [ranked[s].rank for s in "abcd"] == [3, 1, 2, None]
    sharpes = [0.02, 0.08, 0.05]
    var = sum((s - sum(sharpes) / 3) ** 2 for s in sharpes) / 2
    assert ranked["b"].adjusted_score == pytest.approx(dsr(0.08, 3, var, 500, 0.0, 3.0))
    assert ranked["d"].adjusted_score is None
    assert 0.0 <= ranked["a"].adjusted_score <= 1.0


def test_rows_keep_their_plan_order():
    rows = [_row("a", 1.0, sharpe=0.01), _row("b", 2.0, sharpe=0.09)]
    assert [r.strategy for r in rank_rows(rows, "maximize")] == ["a", "b"]


def test_a_minimised_objective_ranks_the_lowest_raw_score_first():
    rows = [_row("a", 1.0, sharpe=0.01), _row("b", 2.0, sharpe=0.09)]
    ranked = rank_rows(rows, "minimize")
    assert [r.raw_rank for r in ranked] == [1, 2]


def test_one_scored_row_is_judged_against_zero():
    (row,) = rank_rows([_row("a", 1.0, sharpe=0.05, bars=300)], "maximize")
    assert row.rank == 1 and row.raw_rank == 1
    assert row.adjusted_score == pytest.approx(dsr(0.05, 1, 0.0, 300, 0.0, 3.0))


def test_too_short_a_record_has_no_adjusted_score():
    (row,) = rank_rows([_row("a", 1.0, sharpe=0.05, bars=2)], "maximize")
    assert row.adjusted_score is None and row.rank is None and row.raw_rank == 1


def test_the_view_and_csv_carry_the_ranks():
    (row,) = rank_rows([_row("a", 1.0, sharpe=0.05)], "maximize")
    view = SweepRowView.model_validate(row.__dict__)
    assert view.rank == 1 and view.raw_rank == 1
    assert view.adjusted_score is not None and math.isfinite(view.adjusted_score)
    record = row_record(row)
    assert record["rank"] == 1 and record["raw_rank"] == 1
    assert record["adjusted_score"] == pytest.approx(row.adjusted_score)
