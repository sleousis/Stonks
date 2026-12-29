"""One rule for the Sharpe inference of a measured return series: the bar
floor, the autocorrelation clip and what an unmeasurable variance gives."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from stonks.lab.survival.walk_forward import psr0
from stonks.stats.sharpe import min_trl, psr, return_moments, sharpe_variance
from stonks.stats.track_record import MIN_BARS, RHO_CLIP, min_trl_of, psr_of, sharpe_se_of

UNEVEN = np.array([0.0036, 0.0015, 0.0003, 0.0133, 0.0004])


def _moments(n: int = 250, seed: int = 4):
    return return_moments(np.random.default_rng(seed).normal(0.0008, 0.01, n))


def test_an_ordinary_series_gives_the_plain_formulas():
    m = _moments()
    assert psr_of(m) == psr(m.sharpe, 0.0, m.n, m.skew, m.kurt, m.rho)
    assert psr_of(m, 0.05) == psr(m.sharpe, 0.05, m.n, m.skew, m.kurt, m.rho)
    assert min_trl_of(m) == min_trl(m.sharpe, 0.0, m.skew, m.kurt, m.rho)
    var = sharpe_variance(m.sharpe, m.n, m.skew, m.kurt, m.rho)
    assert sharpe_se_of(m) == math.sqrt(var)


def test_the_autocorrelation_is_clipped():
    wild = dataclasses.replace(_moments(), rho=1.0)
    at_clip = dataclasses.replace(wild, rho=RHO_CLIP)
    assert psr_of(wild) == psr_of(at_clip)
    assert min_trl_of(wild) == min_trl_of(at_clip)


def test_too_few_bars_or_no_variance_have_no_value():
    few = return_moments(np.array([0.01, 0.02]))
    assert few.n < MIN_BARS
    for moments in (few, return_moments(UNEVEN)):
        assert math.isnan(psr_of(moments))
        assert math.isnan(sharpe_se_of(moments))
        # a negative variance would read as a track record of under one bar
        assert math.isnan(min_trl_of(moments))
    assert math.isnan(psr0(UNEVEN))


def test_no_track_record_is_long_enough_for_a_sharpe_at_or_below_the_bar():
    flat = return_moments(np.zeros(50))
    assert min_trl_of(flat) == math.inf
    assert psr_of(flat) == pytest.approx(0.5)
