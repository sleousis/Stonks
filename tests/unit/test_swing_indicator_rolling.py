"""The playbook's indicator bank computes rolling windows of many columns
in one pass (the playbook speed budget, docs/strategies/investments-swing.md).
The values must equal pandas' column-by-column results bit for bit: the
playbook golden and the classic-values parity rest on it."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.examples._swing_setups._indicators import kdj_columns, rolling_columns


def _frame(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    rows, cols = int(rng.integers(5, 460)), int(rng.integers(1, 25))
    values = np.exp(rng.normal(3.0, 1.0, (rows, cols))) * 10.0 ** int(rng.integers(-2, 7))
    values[rng.random(values.shape) < 0.02] = np.nan
    values[: int(rng.integers(0, 3))] = np.nan
    return values


def _pandas(values: np.ndarray, n: int, how: str) -> np.ndarray:
    roll = pd.DataFrame(values).rolling(n, min_periods=n)
    return (roll.std(ddof=0) if how == "std" else getattr(roll, how)()).to_numpy(dtype=float)


@pytest.mark.parametrize("how", ["mean", "max", "min", "std"])
def test_rolling_columns_equal_pandas_per_column(how):
    for seed in range(60):
        values = _frame(seed)
        for n in (1, 2, 9, 14, 20, 35, 63, 252):
            got = rolling_columns(values, n, how)
            assert got.shape == values.shape
            assert np.array_equal(got, _pandas(values, n, how), equal_nan=True), (seed, n)


def test_rolling_columns_edges():
    one = np.arange(10.0).reshape(-1, 1)
    assert np.array_equal(rolling_columns(one, 3, "max"), _pandas(one, 3, "max"), equal_nan=True)
    # a window longer than the data: all NaN, like pandas
    assert np.isnan(rolling_columns(np.ones((4, 3)), 5, "mean")).all()
    assert rolling_columns(np.empty((0, 3)), 5, "mean").shape == (0, 3)
    with pytest.raises(ValueError):
        rolling_columns(np.ones((4, 3)), 3, "median")


def _kdj_reference(high, low, close, n, m1=3, m2=3):
    """The loop before the speed work (``kdj_columns`` at d02b571a)."""
    hh = pd.DataFrame(high).rolling(n, min_periods=n).max().to_numpy(dtype=float)
    ll = pd.DataFrame(low).rolling(n, min_periods=n).min().to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        valid = ~(np.isnan(hh) | np.isnan(ll) | np.isnan(close))
        span = hh - ll
        moves = valid & (span > 0)
        rsv_part = (close - ll) / span * 100.0 / m1
    k_keep, d_keep = 1 - 1 / m1, 1 - 1 / m2
    k_out = np.empty(close.shape)
    d_out = np.empty(close.shape)
    k_prev = np.full(close.shape[1], 50.0)
    d_prev = np.full(close.shape[1], 50.0)
    for i in range(close.shape[0]):
        k_prev = np.where(moves[i], k_keep * k_prev + rsv_part[i], k_prev)
        d_prev = np.where(moves[i], d_keep * d_prev + k_prev / m2, d_prev)
        k_out[i] = k_prev
        d_out[i] = d_prev
    k_out[~valid] = np.nan
    d_out[~valid] = np.nan
    return k_out, d_out


def test_kdj_columns_equal_the_reference_loop():
    for seed in range(40):
        close = _frame(seed)
        rng = np.random.default_rng(seed + 1000)
        high = close * (1 + np.abs(rng.normal(0, 0.01, close.shape)))
        low = close * (1 - np.abs(rng.normal(0, 0.01, close.shape)))
        # flat stretches: no range, so K and D hold (``moves`` false)
        flat = rng.random(close.shape) < 0.05
        high[flat] = low[flat] = close[flat]
        for n, m1, m2 in ((9, 3, 3), (5, 2, 4)):
            got = kdj_columns(high, low, close, n, m1, m2)
            want = _kdj_reference(high, low, close, n, m1, m2)
            for g, w in zip(got, want, strict=True):
                assert np.array_equal(g, w, equal_nan=True), seed
