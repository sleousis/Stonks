"""Volume flow and breadth helpers of ``investments_swing``
(features/swing_flow.py; R-1420-1, R-1421-1, R-2779-2, R-2255-1, R-108-1)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stonks.features.swing_flow import (
    breadth_above,
    capture_ratios,
    cmf,
    demand_days,
    excess_return,
    new_highs_lows,
    obv,
    power_spike,
    repeated_demand,
    up_down_volume_ratio,
)


def test_obv_adds_on_up_closes_and_subtracts_on_down():
    out = obv(np.array([10.0, 11.0, 10.5, 10.5, 12.0]), np.array([5.0, 10, 20, 30, 40]))
    assert out.tolist() == [0.0, 10.0, -10.0, -10.0, 30.0]


def test_cmf_is_one_when_every_close_is_the_high():
    h = np.full(30, 11.0)
    lo = np.full(30, 9.0)
    c = h.copy()
    v = np.full(30, 100.0)
    out = cmf(h, lo, c, v, n=21)
    assert np.isnan(out[19])
    assert out[-1] == pytest.approx(1.0)


def test_demand_day_needs_up_close_top_quarter_and_volume():
    n = 25
    c = np.full(n, 10.0)
    h = np.full(n, 10.2)
    lo = np.full(n, 9.8)
    v = np.full(n, 100.0)
    c[-1], h[-1], lo[-1], v[-1] = 10.5, 10.55, 10.0, 150.0  # up, top quarter, 1.5x
    assert demand_days(c, h, lo, v)[-1]
    v2 = v.copy()
    v2[-1] = 149.0  # just under 1.5x the 20 session mean
    assert not demand_days(c, h, lo, v2)[-1]
    c3 = c.copy()
    c3[-1] = 10.2  # close location (10.2 - 10) / 0.55 < 0.75
    assert not demand_days(c3, h, lo, v)[-1]


def test_repeated_demand_needs_two_within_window():
    flags = np.zeros(20, dtype=bool)
    flags[[3, 15]] = True
    out = repeated_demand(flags, within=10)
    assert not out[14]
    assert not out[15]  # bar 3 left the 10 bar window
    flags[10] = True
    assert repeated_demand(flags, within=10)[15]


def test_up_down_volume_ratio():
    c = np.array([10.0, 11, 10, 11, 10])
    v = np.array([0.0, 300, 100, 300, 100])
    out = up_down_volume_ratio(c, v, n=4)
    assert out[-1] == pytest.approx(3.0)
    assert np.isnan(out[2])


def test_power_spike_is_a_flag():
    assert power_spike(np.array([300.0, 299.0]), np.array([100.0, 100.0])).tolist() == [True, False]


def test_excess_return_and_missing_inputs():
    c = np.array([100.0, 110.0])
    b = np.array([100.0, 105.0])
    assert excess_return(c, b, 1) == pytest.approx(0.05)
    assert excess_return(c, b, 2) is None
    assert excess_return(c, np.array([np.nan, 105.0]), 1) is None


def test_capture_ratios():
    bench = np.array([0.01, -0.01, 0.02, -0.02])
    stock = np.array([0.02, -0.005, 0.04, -0.01])
    up, down = capture_ratios(stock, bench)
    assert up == pytest.approx(2.0)
    assert down == pytest.approx(0.5)
    assert capture_ratios(stock[[0, 2]], bench[[0, 2]])[1] is None


def test_new_highs_lows_counts_full_windows_only():
    rising = np.arange(1.0, 11.0)
    falling = rising[::-1].copy()
    short = np.concatenate([[np.nan] * 5, np.arange(1.0, 6.0)])
    highs, lows = new_highs_lows(np.vstack([rising, falling, short]), n=5)
    assert highs[-1] == 2  # rising, and short has a full window at the end
    assert lows[-1] == 1
    assert highs[3] == 0  # warm-up


def test_breadth_above_matches_pandas_ewm():
    rng = np.random.default_rng(0)
    m = 100 + np.cumsum(rng.normal(size=(4, 80)), axis=1)
    out = breadth_above(m, ema=10)
    ema = pd.DataFrame(m.T).ewm(span=10, adjust=False).mean().to_numpy().T
    assert out[-1] == pytest.approx(float((m[:, -1] > ema[:, -1]).mean()))
    assert np.isnan(out[5])  # no name has 10 closes yet


# ---- flow evidence (design 4.3, rank family "flow") ------------------------------

from stonks.features.swing_flow import (  # noqa: E402
    flow_evidence,
    force_index,
    historical_volatility,
)
from stonks.strategies.examples._swing_types import Bars  # noqa: E402


def _bars(close, volume, spread=0.01):
    c = np.asarray(close, dtype=float)
    return Bars(
        stamps=np.arange(len(c)).astype("datetime64[D]").astype("datetime64[ns]"),
        open=c,
        high=c * (1 + spread),
        low=c * (1 - spread),
        close=c,
        volume=np.asarray(volume, dtype=float),
    )


def test_force_index_is_change_times_volume_smoothed():
    out = force_index(np.array([10.0, 11.0, 10.0]), np.array([1.0, 100.0, 50.0]), span=2)
    assert np.isnan(out[0])
    assert out[1] == pytest.approx(100.0)
    # alpha 2/3: 100 + 2/3 * (-50 - 100)
    assert out[2] == pytest.approx(0.0)


def test_historical_volatility_needs_the_window():
    assert historical_volatility(np.full(5, 10.0), 6) is None
    flat = historical_volatility(np.full(10, 10.0), 6)
    assert flat == pytest.approx(0.0)


def test_flow_evidence_r_1086_1_canslim_volume_and_demand():
    n = 120
    close = 100 * np.exp(0.002 * np.arange(n))
    volume = np.full(n, 1000.0)
    volume[-1] = 1500.0  # 1.5x the 50 day mean: CAN SLIM 1.4x and a demand day
    ev = flow_evidence(_bars(close, volume))
    assert ev["canslim_volume"] is True
    assert ev["power_spike"] is False
    assert ev["obv_rising"] is True
    assert ev["demand_days"] >= 0
    low_vol = volume.copy()
    low_vol[-1] = 1300.0
    assert flow_evidence(_bars(close, low_vol))["canslim_volume"] is False


def test_flow_evidence_short_history_is_empty_not_an_error():
    assert flow_evidence(_bars([10.0], [1.0])) == {}
    ev = flow_evidence(_bars(np.full(10, 10.0), np.full(10, 5.0)))
    assert "ud_ratio" not in ev and "canslim_volume" not in ev


def test_flow_evidence_reads_the_last_bar_only_from_the_past():
    """The evidence of day t depends only on bars up to t: changing a later
    bar, or the bars before the longest window, leaves it unchanged."""
    rng = np.random.default_rng(3)
    close = 100 + np.cumsum(rng.normal(size=200))
    volume = rng.integers(500, 1500, size=200).astype(float)
    early = flow_evidence(_bars(close[:150], volume[:150]))
    later = close.copy()
    later[150:] *= 3.0
    assert flow_evidence(_bars(later[:150], volume[:150])) == early
