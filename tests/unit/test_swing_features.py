"""Unit tests for the swing setup features (features/swing.py)."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from stonks.features.swing import (
    Base,
    Range,
    TemplateResult,
    bollinger,
    detect_base,
    detect_range,
    ibd_weighted_return,
    kdj,
    percentile_ranks,
    rolling_extreme,
    rs_line,
    trend_template,
    volume_multiple,
)


def _s(values, start: str = "2024-01-01") -> pd.Series:
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


# --- KDJ -------------------------------------------------------------------


def test_kdj_hand_computed_first_bars():
    high = _s([10, 11, 12, 13])
    low = _s([8, 9, 10, 11])
    close = _s([9, 10, 12, 12])
    out = kdj(high, low, close, n=3, m1=3, m2=3)
    assert list(out.columns) == ["k", "d", "j"]
    assert out.iloc[:2].isna().all().all()
    # bar 2: RSV = (12 - 8) / (12 - 8) * 100 = 100
    k2 = 2 / 3 * 50 + 100 / 3
    d2 = 2 / 3 * 50 + k2 / 3
    assert out["k"].iloc[2] == pytest.approx(k2)
    assert out["d"].iloc[2] == pytest.approx(d2)
    assert out["j"].iloc[2] == pytest.approx(3 * k2 - 2 * d2)
    # bar 3: RSV = (12 - 9) / (13 - 9) * 100 = 75
    k3 = 2 / 3 * k2 + 75 / 3
    d3 = 2 / 3 * d2 + k3 / 3
    assert out["k"].iloc[3] == pytest.approx(k3)
    assert out["d"].iloc[3] == pytest.approx(d3)
    assert out["j"].iloc[3] == pytest.approx(3 * k3 - 2 * d3)


def test_kdj_default_nan_before_nine_bars():
    rng = np.random.default_rng(1)
    close = _s(100 + rng.normal(0, 1, 30).cumsum())
    out = kdj(close + 1, close - 1, close)
    assert out.iloc[:8].isna().all().all()
    assert out.iloc[8:].notna().all().all()


def test_kdj_zero_range_keeps_previous_values():
    high = _s([10, 11, 12, 12, 12, 12])
    low = _s([8, 9, 10, 12, 12, 12])
    close = _s([9, 10, 12, 12, 12, 12])
    out = kdj(high, low, close, n=3)
    # bar 5 window (bars 3..5) has zero range: K and D carry over from bar 4
    assert out["k"].iloc[5] == pytest.approx(out["k"].iloc[4])
    assert out["d"].iloc[5] == pytest.approx(out["d"].iloc[4])


def test_kdj_flat_from_start_stays_at_fifty():
    flat = _s([5.0] * 12)
    out = kdj(flat, flat, flat)
    assert out["k"].iloc[-1] == pytest.approx(50)
    assert out["d"].iloc[-1] == pytest.approx(50)
    assert out["j"].iloc[-1] == pytest.approx(50)


def test_kdj_short_history_all_nan():
    s = _s([1, 2, 3])
    out = kdj(s, s, s)
    assert len(out) == 3
    assert out.isna().all().all()


# --- Bollinger -------------------------------------------------------------


def test_bollinger_population_std():
    close = _s([1, 2, 3, 4])
    out = bollinger(close, n=4, k=2.0)
    assert list(out.columns) == ["middle", "upper", "lower"]
    std = np.std([1, 2, 3, 4], ddof=0)
    assert out["middle"].iloc[-1] == pytest.approx(2.5)
    assert out["upper"].iloc[-1] == pytest.approx(2.5 + 2 * std)
    assert out["lower"].iloc[-1] == pytest.approx(2.5 - 2 * std)
    assert out.iloc[:3].isna().all().all()


# --- RS line ---------------------------------------------------------------


def test_rs_line_common_dates_only():
    close = _s([10, 20, 30])
    index_close = pd.Series([5.0, 10.0], index=close.index[1:])
    out = rs_line(close, index_close)
    assert list(out.index) == list(close.index[1:])
    assert out.tolist() == pytest.approx([4.0, 3.0])


# --- IBD weighted return ---------------------------------------------------


def test_ibd_weighted_return_formula():
    close = np.linspace(50, 100, 300)
    got = ibd_weighted_return(close)

    def r(n):
        return close[-1] / close[-1 - n] - 1

    want = 0.4 * r(63) + 0.2 * r(126) + 0.2 * r(189) + 0.2 * r(252)
    assert got == pytest.approx(want)


def test_ibd_weighted_return_short_or_bad():
    assert ibd_weighted_return(np.ones(252)) is None
    assert ibd_weighted_return(np.ones(253)) == pytest.approx(0.0)
    bad = np.ones(253)
    bad[0] = 0.0
    assert ibd_weighted_return(bad) is None
    nan = np.ones(253)
    nan[-1] = np.nan
    assert ibd_weighted_return(nan) is None


# --- Percentile ranks ------------------------------------------------------


def test_percentile_ranks_basic_ties_and_nan():
    assert percentile_ranks({"a": 1.0, "b": 2.0, "c": 3.0}) == pytest.approx(
        {"a": 0.0, "b": 50.0, "c": 100.0}
    )
    ties = percentile_ranks({"a": 1.0, "b": 2.0, "c": 2.0})
    assert ties["b"] == pytest.approx(ties["c"])
    assert ties["b"] == pytest.approx(75.0)
    assert percentile_ranks({"x": 0.3}) == {"x": 100.0}
    out = percentile_ranks({"a": 1.0, "b": float("nan"), "c": 2.0})
    assert out == pytest.approx({"a": 0.0, "c": 100.0})
    assert percentile_ranks({}) == {}


# --- Trend Template --------------------------------------------------------


def _uptrend(n: int = 300) -> tuple[pd.Series, pd.Series, pd.Series]:
    close = _s(np.linspace(50, 100, n))
    return close, close * 1.01, close * 0.99


def test_trend_template_passes_on_steady_uptrend():
    close, high, low = _uptrend()
    res = trend_template(close, high, low, rs_rank=90.0)
    assert isinstance(res, TemplateResult)
    assert len(res.checks) == 8
    assert all(v is True for v in res.checks.values())
    assert res.passed


def test_trend_template_low_rs_fails():
    close, high, low = _uptrend()
    res = trend_template(close, high, low, rs_rank=50.0)
    assert res.checks["rs_rank"] is False
    assert not res.passed


def test_trend_template_missing_rs_and_short_history():
    close, high, low = _uptrend()
    res = trend_template(close, high, low, rs_rank=None)
    assert res.checks["rs_rank"] is None
    assert not res.passed
    short_c, short_h, short_l = _uptrend(150)
    res = trend_template(short_c, short_h, short_l, rs_rank=90.0)
    assert not res.passed
    assert res.checks["sma200_rising"] is None
    assert res.checks["near_52w_high"] is None


def test_trend_template_downtrend_fails():
    close = _s(np.linspace(100, 50, 300))
    res = trend_template(close, close * 1.01, close * 0.99, rs_rank=90.0)
    assert res.checks["sma150_above_sma200"] is False
    assert res.checks["sma200_rising"] is False
    assert not res.passed


# --- Base ------------------------------------------------------------------


def _vcp(volume_dry: bool = True):
    # 50 lead-in bars, then a 36 bar base with three shrinking contractions.
    lead = list(np.linspace(80, 100, 50))
    thirds = [(100, 85), (98, 90), (97, 93)]
    highs, lows = [h + 1 for h in lead], [x - 1 for x in lead]
    for hi, lo in thirds:
        highs += [hi] * 12
        lows += [lo] * 12
    closes = [(h + lo) / 2 for h, lo in zip(highs, lows, strict=True)]
    vol = [1000.0] * len(highs)
    if volume_dry:
        vol[-10:] = [500.0] * 10
    else:
        vol[-10:] = [3000.0] * 10
    return _s(highs), _s(lows), _s(closes), _s(vol)


def test_detect_base_vcp():
    high, low, close, vol = _vcp()
    base = detect_base(high, low, close, vol, base_bars=36)
    assert isinstance(base, Base)
    assert base.pivot == pytest.approx(100)
    assert base.low == pytest.approx(85)
    assert base.depth == pytest.approx(0.15)
    assert base.last_contraction_low == pytest.approx(93)
    assert base.last_contraction_depth == pytest.approx(4 / 97)
    assert base.contracting
    assert base.volume_dry


def test_detect_base_volume_not_dry_and_wide_last_third():
    high, low, close, vol = _vcp(volume_dry=False)
    base = detect_base(high, low, close, vol, base_bars=36, max_last_contraction=0.03)
    assert base is not None
    assert not base.volume_dry
    assert not base.contracting


def test_detect_base_expanding_ranges_not_contracting():
    high = _s([100] * 12 + [99] * 12 + [99] * 12)
    low = _s([95] * 12 + [93] * 12 + [90] * 12)
    close = (high + low) / 2
    vol = _s([1.0] * 36)
    base = detect_base(high, low, close, vol, base_bars=36)
    assert base is not None
    assert not base.contracting
    assert not base.volume_dry  # fewer than 50 volumes


def test_detect_base_too_deep_or_short():
    high = _s([100] * 35)
    low = _s([50] * 35)
    close = _s([75] * 35)
    vol = _s([1.0] * 35)
    assert detect_base(high, low, close, vol) is None
    assert detect_base(high[:10], low[:10], close[:10], vol[:10]) is None


def test_detect_base_nan_returns_none():
    high, low, close, vol = _vcp()
    high.iloc[-3] = np.nan
    assert detect_base(high, low, close, vol, base_bars=36) is None


# --- Range -----------------------------------------------------------------


def test_detect_range_with_touches():
    high = _s([110, 105, 109.5, 106, 110, 104] * 4)[:20]
    low = _s([100, 103, 100.5, 102, 101, 104] * 4)[:20]
    rng = detect_range(high, low)
    assert isinstance(rng, Range)
    assert rng.upper == pytest.approx(110)
    assert rng.lower == pytest.approx(100)
    assert rng.height_pct == pytest.approx(0.10)
    assert rng.upper_touches >= 2
    assert rng.lower_touches >= 2


def test_detect_range_too_tall_or_too_few_touches():
    high = _s([130] + [105] * 19)
    low = _s([100] * 20)
    assert detect_range(high, low) is None  # 30% tall
    high = _s([110] + [104] * 19)
    low = _s([100] * 20)
    assert detect_range(high, low) is None  # one upper touch


def test_detect_range_flat_and_short():
    flat = _s([50.0] * 20)
    rng = detect_range(flat, flat)
    assert rng is not None
    assert rng.height_pct == 0.0
    assert rng.upper_touches == 20
    assert detect_range(flat[:5], flat[:5]) is None


# --- Volume multiple -------------------------------------------------------


def test_volume_multiple():
    vol = _s([100.0] * 20 + [250.0])
    assert volume_multiple(vol) == pytest.approx(2.5)
    assert volume_multiple(vol[:10]) is None
    assert volume_multiple(_s([0.0] * 20 + [5.0])) is None
    nan = _s([100.0] * 20 + [float("nan")])
    assert volume_multiple(nan) is None
    assert not math.isnan(volume_multiple(_s([1.0] * 3), window=2) or 0.0)


@pytest.mark.parametrize("n", [1, 3, 9, 50])
def test_rolling_extreme_is_pandas_rolling_max_and_min_bit_for_bit(n):
    rng = np.random.default_rng(7)
    x = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 120)))
    x[[5, 40, 41]] = np.nan
    series = pd.Series(x)
    for highest, expected in ((True, series.rolling(n).max()), (False, series.rolling(n).min())):
        got = rolling_extreme(x, n, highest=highest)
        assert got.tobytes() == expected.to_numpy(dtype=float).tobytes()
    assert np.isnan(rolling_extreme(x[:2], 9, highest=True)).all()
