"""Relative strength and leadership evidence of the ``investments_swing``
playbook engine (design section 4.3; R-41-1, R-40-1, R-68-1, R-2255-1,
R-2256-1, R-2257-1, R-4125-1, R-1657-1)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.examples._swing_strength import strength, strength_of
from stonks.strategies.examples._swing_types import SectorView
from tests.unit._swing_lake import AS_OF, DATES, N, frame, lake_factory, trend


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


def test_leader_passes_rs_highs_and_vf_tests():
    n = 300
    rng = np.random.default_rng(0)
    bench_r = rng.normal(0.0003, 0.01, n)
    bench = 100 * np.exp(np.cumsum(bench_r))
    # up 1.5x the benchmark on up days, half on down days: a leader
    stock_r = np.where(bench_r > 0, 1.5 * bench_r, 0.5 * bench_r)
    stock = 100 * np.exp(np.cumsum(stock_r))
    out = strength_of(stock, bench, bench, base_bars=35)
    assert out["rs20_index"] > 0
    assert out["rs_high_market"] is True
    assert out["rs_high_sector"] is True
    assert out["rs_high_both"] is True
    assert out["rs_trend"] is True
    assert out["up_capture"] > 1.0 and out["down_capture"] < 1.0
    assert out["vf_tests"] >= 2
    assert {"mom4w", "mom12w", "mom24w"} <= set(out)


def test_laggard_fails_them():
    n = 300
    rng = np.random.default_rng(1)
    bench_r = rng.normal(0.0003, 0.01, n)
    bench = 100 * np.exp(np.cumsum(bench_r))
    stock_r = np.where(bench_r > 0, 0.5 * bench_r, 1.5 * bench_r)
    stock = 100 * np.exp(np.cumsum(stock_r))
    out = strength_of(stock, bench, None)
    assert out["rs20_index"] < 0
    assert out["rs_high_market"] is False
    assert "rs_high_sector" not in out and "rs_high_both" not in out
    assert out["up_capture"] < 1.0 and out["down_capture"] > 1.0


def test_short_history_leaves_items_unavailable():
    out = strength_of(np.full(30, 10.0), np.full(30, 10.0), None)
    assert "rs_high_market" not in out and "mom12w" not in out and "vf_tests" not in out
    assert out["rs20_index"] == 0.0


def test_strength_reads_the_lake_and_aligns_the_etf(make_lake):
    lake = make_lake({"SPY.US": trend(0.0005), "XLK.US": trend(0.0008), "A.US": trend(0.002)})
    view = SectorView(
        leaders=("XLK.US",), ticker_etf={"A.US": "XLK.US"}, proxied=frozenset(), etf_returns={}
    )
    got = strength(lake, ["A.US", "NONE.US"], AS_OF, view, {})
    assert got["NONE.US"] == {}
    assert got["A.US"]["rs20_index"] > 0 and got["A.US"]["rs20_sector"] > 0
    assert got["A.US"]["rs_high_both"] is True


def test_no_bar_after_the_decision_is_used(make_lake):
    rng = np.random.default_rng(2)
    a = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.015, N)))
    full = make_lake({"SPY.US": trend(0.0005), "A.US": a})
    cut = N - 15
    short = make_lake({})
    short.upsert_prices(
        pd.concat(
            [
                frame("SPY.US", trend(0.0005)[:cut], DATES[:cut]),
                frame("A.US", a[:cut], DATES[:cut]),
            ],
            ignore_index=True,
        )
    )
    view = SectorView(leaders=(), ticker_etf={}, proxied=frozenset(), etf_returns={})
    day = DATES[cut - 1].date()
    assert strength(full, ["A.US"], day, view, {}) == strength(short, ["A.US"], day, view, {})


def test_strength_fails_soft():
    view = SectorView(leaders=(), ticker_etf={}, proxied=frozenset(), etf_returns={})
    assert strength(object(), ["A.US"], AS_OF, view, {}) in ({}, {"A.US": {}})
