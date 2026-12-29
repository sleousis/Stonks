"""The batched newest values of a formula (REQ-UNIV-SCR-12) are the ones the
per-ticker path gives, on a random lake with splits, dividends, vendor
adjusted closes, gaps, stale names and bars after the date (P12)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.core.corporate_actions import Dividend, Split
from stonks.factors import latest
from stonks.factors.engine import latest_values
from stonks.factors.latest import LatestValues
from stonks.factors.registry import factor_sets, get_factor
from stonks.features.price_adjustment import SeriesAdjustment, many_series_factors
from stonks.screener.data import ScreenData
from stonks.store.lake import DuckDBLake

AS_OF = date(2024, 12, 31)
FACTORS = [*factor_sets()["setups"], "ROC20", "reversal_1m"]


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    rng = np.random.default_rng(5)
    lake = DuckDBLake(tmp_path_factory.mktemp("latest") / "lake.duckdb")
    lake.migrate()
    frames, splits, dividends = [], [], []
    for i in range(30):
        end = AS_OF - timedelta(days=int(rng.choice([0, 1, 30]))) if i % 4 else AS_OF
        days = pd.bdate_range(end=end + timedelta(days=9 * (i % 3 == 0)), periods=20 + 11 * i)
        close = 30.0 * np.exp(np.cumsum(rng.normal(0, 0.02, len(days))))
        adj = close * np.linspace(0.9, 1.0, len(days)) if i % 2 else close.copy()
        adj[rng.random(len(days)) < 0.1] = np.nan
        frames.append(
            pd.DataFrame(
                {
                    "ticker": f"N{i:02d}.US",
                    "date": [d.date() for d in days],
                    "open": close * rng.uniform(0.98, 1.02, len(days)),
                    "high": close * 1.03,
                    "low": close * rng.uniform(0.94, 0.97, len(days)),
                    "close": close,
                    "adj_close": adj,
                    "volume": rng.integers(1_000, 1_000_000, len(days)),
                }
            )
        )
        if i % 5 == 0:
            splits.append({"ticker": f"N{i:02d}.US", "date": days[-12].date(), "ratio": 3.0})
        if i % 3 == 0:
            dividends.append({"ticker": f"N{i:02d}.US", "ex_date": days[-15].date(), "amount": 0.4})
    lake.upsert_prices(pd.concat(frames, ignore_index=True))
    lake.upsert_stock_splits(pd.DataFrame(splits))
    extra = {"currency": "USD", "pay_date": None, "record_date": None, "declaration_date": None}
    lake.upsert_dividends(pd.DataFrame(dividends).assign(**extra))
    yield lake
    lake.close()


def _names() -> list[str]:
    return [f"N{i:02d}.US" for i in range(30)] + ["GHOST.US"]


@pytest.mark.parametrize("order", [FACTORS, FACTORS[::-1]])
def test_the_batched_values_are_the_per_ticker_ones(lake, order):
    at = datetime.combine(AS_OF, time())
    batch = LatestValues(lake, _names(), at)
    seen = 0
    for factor_id in order:
        node = get_factor(factor_id).node
        want = latest_values(node, lake, _names(), at)
        assert batch.values(node) == pytest.approx(want), factor_id
        seen += len(want)
    assert seen > 50


def test_a_screen_reads_the_bars_of_its_formulas_once_per_window(lake, monkeypatch):
    reads = []
    real = latest.LatestValues._read
    monkeypatch.setattr(
        latest.LatestValues, "_read", lambda self, start: reads.append(start) or real(self, start)
    )
    data = ScreenData(lake, _names(), AS_OF)
    for factor_id in ("vcp", "nr7", "squeeze", "hammer"):
        data.factor_values(factor_id)
    assert len(reads) == 1


def test_no_tickers_and_no_bars_give_nothing(lake):
    node = get_factor("nr7").node
    assert LatestValues(lake, [], AS_OF).values(node) == {}
    assert LatestValues(lake, ["GHOST.US"], AS_OF).values(node) == {}


def test_many_series_factors_are_the_single_series_ones():
    rng = np.random.default_rng(9)
    days = pd.bdate_range("2024-01-01", periods=12)
    events = {
        1: [Dividend("B", days[4].date(), 0.5), Split("B", days[7].date(), 2.0)],
        2: [Split("C", days[0].date(), 2.0)],  # before the first bar: nothing to adjust
    }
    parts = []
    for code in range(6):
        close = rng.uniform(10, 20, len(days))
        adj = close * np.linspace(0.8, 1.0, len(days))
        if code == 3:
            adj = close * 0.9  # one constant ratio is the identity
        if code == 4:
            adj[:] = np.nan
        if code == 5:
            adj[[0, 5, 11]] = np.nan
        parts.append(
            pd.DataFrame({"code": code, "timestamp": days, "close": close, "adj_close": adj})
        )
    frame = pd.concat(parts, ignore_index=True)
    price, volume = many_series_factors(
        frame["code"].to_numpy(),
        frame["timestamp"].to_numpy(dtype="datetime64[us]"),
        frame["close"].to_numpy(),
        frame["adj_close"].to_numpy(),
        lambda code: events.get(code, []),
    )
    for code, rows in frame.groupby("code"):
        one = SeriesAdjustment.build(rows.reset_index(drop=True), events.get(int(code), []))
        ones = np.ones(len(rows))
        np.testing.assert_array_equal(price[rows.index], ones if one.price is None else one.price)
        np.testing.assert_array_equal(
            volume[rows.index], ones if one.volume is None else one.volume
        )
