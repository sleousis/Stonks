"""REQ-LAB-SURV-15: Harvey and Liu's haircut Sharpe with a Bonferroni
adjustment for the number of tries."""

from __future__ import annotations

import math

import pytest
from scipy.stats import norm

from stonks.stats.sharpe import haircut_sharpe


def test_matches_the_formula_by_hand():
    # SR 1.0 over 10 years: t = sqrt(10), p = 2 * sf(t); 200 tries multiply it.
    t = math.sqrt(10.0)
    p = 2 * norm.sf(t)
    expected = norm.isf(min(1.0, 200 * p) / 2) / math.sqrt(10.0)
    assert haircut_sharpe(1.0, 10.0, 200) == pytest.approx(expected)
    assert 0.0 < expected < 1.0


def test_more_tries_cut_more():
    cuts = [haircut_sharpe(1.2, 5.0, n) for n in (1, 2, 10, 100, 1000)]
    assert cuts[0] == 1.2
    assert all(a > b for a, b in zip(cuts, cuts[1:], strict=False))


def test_a_long_record_keeps_more_of_its_sharpe():
    assert haircut_sharpe(1.0, 20.0, 50) > haircut_sharpe(1.0, 3.0, 50)


def test_a_weak_sharpe_after_many_tries_is_cut_to_zero():
    assert haircut_sharpe(0.3, 1.0, 1000) == 0.0


@pytest.mark.parametrize("sr", [0.0, -0.5, math.nan])
def test_nothing_to_haircut_stays_as_it_is(sr):
    out = haircut_sharpe(sr, 2.0, 100)
    assert out == sr or (math.isnan(sr) and math.isnan(out))


def test_years_must_be_positive():
    with pytest.raises(ValueError):
        haircut_sharpe(1.0, 0.0, 10)
