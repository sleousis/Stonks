"""Price pattern helpers of the swing playbook (features/swing_patterns.py)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stonks.features import swing_patterns as sp


def test_swing_pivots_are_set_on_the_confirmation_bar():
    high = np.array([1, 2, 3, 5, 3, 2, 1, 2, 3], dtype=float)
    low = high - 1
    highs, _ = sp.swing_points(high, low, 2)
    assert highs.tolist() == [3]
    sh, _ = sp.swing_pivots(high, low, 2)
    assert np.isnan(sh[3]) and sh[5] == 5.0  # known two bars later (R-532-1)


def test_swing_pivots_never_use_later_bars():
    rng = np.random.default_rng(1)
    high = rng.random(200).cumsum()
    low = high - 1
    full_h, full_l = sp.swing_pivots(high, low, 3)
    cut_h, cut_l = sp.swing_pivots(high[:150], low[:150], 3)
    np.testing.assert_array_equal(full_h[:150], cut_h)
    np.testing.assert_array_equal(full_l[:150], cut_l)


def test_ties_are_not_pivots():
    high = np.array([1, 2, 5, 5, 2, 1], dtype=float)
    assert sp.swing_points(high, high - 1, 2)[0].tolist() == []


def test_contractions_from_the_base_high():
    # 100 -> 80 -> 97 -> 89 -> 95 -> 91 -> 92
    xs = [0, 8, 16, 23, 29, 33, 34]
    ys = [100, 80, 97, 89, 95, 91, 92]
    c = np.interp(np.arange(35), xs, ys)
    found = sp.contractions(c, c, 5)
    assert [round(x.depth, 3) for x in found] == [0.2, round(8 / 97, 3), round(4 / 95, 3)]
    assert [x.low for x in found] == [80, 89, 91]


def test_close_location_and_ranges():
    clv = sp.close_location(np.array([10.0, 5.0]), np.array([0.0, 5.0]), np.array([7.5, 5.0]))
    assert clv.tolist() == [0.75, 0.5]
    high = np.array([10, 9, 8, 7, 6, 5, 4.5, 6], dtype=float)
    low = np.array([0, 1, 2, 3, 4, 4.4, 4.4, 0], dtype=float)
    nr = sp.narrow_range(high, low, 7)
    assert nr.tolist() == [False] * 6 + [True, False]
    assert sp.inside_day(high, low)[1] and sp.outside_day(high, low)[7]
    top, bottom = sp.nbar_envelope(high, low, 3)
    assert top[2] == 10 and bottom[2] == 0 and np.isnan(top[1])


def test_elder_impulse_flat_is_neutral():
    flat = np.full(60, 10.0)
    assert np.nansum(np.abs(sp.elder_impulse(flat))) == 0
    # an accelerating move keeps the MACD histogram moving with the EMA
    t = np.linspace(0, 3, 60)
    assert sp.elder_impulse(10 + np.exp(t))[-1] == 1.0
    assert sp.elder_impulse(40 - np.exp(t))[-1] == -1.0


def test_weekly_bars_use_completed_weeks_only():
    stamps = pd.bdate_range("2025-01-06", periods=15).to_numpy()  # three full weeks
    c = np.arange(15, dtype=float)
    weekly, done = sp.weekly_bars(stamps, c, c + 1, c - 1, c, np.ones(15))
    assert weekly["close"].tolist() == [4.0, 9.0, 14.0]
    # every day of week 0 sees no completed week; week 1 sees week 0
    assert done.tolist() == [-1] * 5 + [0] * 5 + [1] * 5
    daily = sp.weekly_to_daily(weekly["close"], done)
    assert np.isnan(daily[4]) and daily[5] == 4.0 and daily[14] == 9.0


def test_oscillators_are_bounded():
    rng = np.random.default_rng(3)
    c = 50 + rng.normal(0, 1, 300).cumsum()
    rsi = sp.rsi_wilder(c, 14)
    assert np.isnan(rsi[:14]).all() and np.nanmin(rsi) >= 0 and np.nanmax(rsi) <= 100
    k, d = sp.stochastic(c + 1, c - 1, c)
    assert np.nanmin(k) >= 0 and np.nanmax(k) <= 100 and np.isnan(d[:17]).all()
    er = sp.efficiency_ratio(c, 10)
    assert np.nanmin(er) >= 0 and np.nanmax(er) <= 1
    assert len(sp.macd_hist(c)) == 300
    assert len(sp.force_index(c, np.ones(300))) == 300


def test_fib_levels():
    levels = sp.fib_levels(100.0, 200.0)
    assert levels["r500"] == 150.0
    assert levels["x236"] == pytest.approx(223.6)
    assert levels["x618"] == pytest.approx(261.8)


def test_hv_ratio_is_low_after_a_quiet_week_and_causal():
    """R-987-1: HV6 over HV100, evidence of contraction only."""
    rng = np.random.default_rng(3)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 300)))
    close[-7:] = close[-8] * (1 + 0.0005 * np.arange(1, 8) * (-1) ** np.arange(7))
    r = sp.hv_ratio(close)
    assert np.isnan(r[:100]).all()
    assert r[-1] < 0.5
    np.testing.assert_array_equal(sp.hv_ratio(close[:250]), r[:250])


def test_ichimoku_spans_are_displaced_and_causal():
    """R-3194-1: the cloud a bar sees was computed 26 bars earlier."""
    n = 200
    close = np.linspace(50, 150, n)
    ic = sp.ichimoku(close + 1, close - 1, close)
    assert np.isnan(ic["span_b"][: 51 + 26]).all()
    assert ic["bull"][-1]
    cut = sp.ichimoku(close[:150] + 1, close[:150] - 1, close[:150])
    np.testing.assert_array_equal(cut["bull"], ic["bull"][:150])
    falling = sp.ichimoku(close[::-1] + 1, close[::-1] - 1, close[::-1])
    assert not falling["bull"].any()


def test_the_trend_ema_does_not_depend_on_the_read_length():
    """C8: the trend gate's EMA reads 4 spans of extra closes, so two
    decisions that read different window lengths agree on a shared bar."""
    import numpy as np

    from stonks.strategies.examples._swing_setups._indicators import long_emas, warm_up_bars

    rng = np.random.default_rng(3)
    closes = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, 3000)))
    span = 200
    short_window, long_window = 432, 864
    short = long_emas([closes[-(short_window + warm_up_bars(span)) :]], span, [short_window])[0]
    longer = long_emas([closes[-(long_window + warm_up_bars(span)) :]], span, [long_window])[0]
    shared = longer[-short_window:]
    assert np.max(np.abs(short / shared - 1)) < 5e-4


def _swing_points_by_window(high, low, k):
    """The window definition the fast swing_points must match."""
    h, lo = np.asarray(high, dtype=float), np.asarray(low, dtype=float)
    if k < 1 or len(h) < 2 * k + 1:
        return np.array([], dtype=int), np.array([], dtype=int)
    hw = np.lib.stride_tricks.sliding_window_view(h, 2 * k + 1)
    lw = np.lib.stride_tricks.sliding_window_view(lo, 2 * k + 1)
    with np.errstate(invalid="ignore"):
        is_high = (hw[:, k][:, None] > np.delete(hw, k, axis=1)).all(axis=1) & ~np.isnan(hw[:, k])
        is_low = (lw[:, k][:, None] < np.delete(lw, k, axis=1)).all(axis=1) & ~np.isnan(lw[:, k])
    return np.flatnonzero(is_high) + k, np.flatnonzero(is_low) + k


@pytest.mark.parametrize("seed", range(6))
def test_swing_points_match_the_window_definition(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(1, 300))
    high = np.round(100 + rng.normal(0, 2, n).cumsum(), 0)  # rounding makes ties
    low = high - np.round(rng.uniform(0, 3, n), 0)
    if n > 10:
        high[rng.integers(0, n, 3)] = np.nan
        low[rng.integers(0, n, 3)] = np.nan
    for k in (1, 2, 3, 5):
        got = sp.swing_points(high, low, k)
        want = _swing_points_by_window(high, low, k)
        assert np.array_equal(got[0], want[0]) and np.array_equal(got[1], want[1])
