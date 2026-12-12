"""REQ-PORT-RULE-23: the portfolio volatility rule's covariance is the last
row of pandas' EWMA covariance, computed in closed form so 100 positions
stay well inside the risk step's 1 second."""

from __future__ import annotations

import time

import numpy as np
import pandas as pd
import pytest

from stonks.production.rules.portfolio_vol import COV_SPAN, MIN_RETURNS, _covariance


def _reference(returns: pd.DataFrame) -> np.ndarray:
    """The covariance as pandas computes it, NaN pairs bounded the same way."""
    ewm = returns.ewm(span=COV_SPAN, min_periods=MIN_RETURNS).cov()
    last = ewm.loc[returns.index[-1]].reindex(index=returns.columns, columns=returns.columns)
    cov = last.to_numpy(dtype=float)
    var = np.diag(cov)
    bound = np.sqrt(np.outer(var, var))
    return np.where(np.isnan(cov), bound, cov)


def _returns(n_tickers: int, bars: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame(
        rng.normal(0.0, 0.015, (bars, n_tickers)),
        index=pd.bdate_range(end="2026-09-25", periods=bars),
        columns=[f"T{i}" for i in range(n_tickers)],
    )
    frame.iloc[0] = np.nan  # the first diff
    return frame


def test_matches_pandas_on_full_history():
    returns = _returns(12, 260, seed=1)
    np.testing.assert_allclose(_covariance(returns), _reference(returns), rtol=1e-9, atol=1e-15)


def test_matches_pandas_with_short_and_gappy_columns():
    returns = _returns(8, 120, seed=2)
    returns.iloc[:90, 1] = np.nan  # 30 returns: enough
    returns.iloc[:110, 2] = np.nan  # 10 returns: too few, bounded by NaN
    returns.iloc[40:60, 3] = np.nan  # a gap in the middle
    returns.iloc[:, 4] = 0.0  # a flat series
    expected = _reference(returns)
    got = _covariance(returns)
    assert np.array_equal(np.isnan(got), np.isnan(expected))
    np.testing.assert_allclose(got, expected, rtol=1e-9, atol=1e-15)


@pytest.mark.parametrize("bars", [1, MIN_RETURNS, MIN_RETURNS + 1])
def test_matches_pandas_at_the_minimum_history(bars):
    returns = _returns(3, bars, seed=3)
    expected = _reference(returns)
    got = _covariance(returns)
    assert np.array_equal(np.isnan(got), np.isnan(expected))
    np.testing.assert_allclose(got, expected, rtol=1e-9, atol=1e-15)


def test_one_hundred_forty_tickers_take_well_under_the_old_time():
    returns = _returns(140, 260, seed=4)
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        _covariance(returns)
        best = min(best, time.perf_counter() - started)
    # pandas took about 1.5 s here; the closed form takes milliseconds.
    assert best < 0.3
