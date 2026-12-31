"""A rank test of many names reads them in parts and keeps its tables, with
the same numbers as reading everything at once (REQ-LEAD-RANK-11)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.costs import CostModelSettings
from stonks.core.interval import Interval
from stonks.factors import leaf_panels
from stonks.factors.engine import PanelRequest, panel_from_lake
from stonks.factors.expression import parse_factor
from stonks.lab import market_cache, vectorized
from stonks.lab.market_cache import MarketPanelCache, cached_market_panel
from stonks.lab.vectorized import market_panel
from stonks.store.lake import DuckDBLake

NAMES = tuple(f"S{i}.US" for i in range(7))
FORMULAS = (
    "$close / Ref($close, 5) - 1",
    "Std($close / Ref($close, 1) - 1, 20)",
    "Mean($volume, 5) / Mean($volume, 30)",
    "CSRank($close / Ref($close, 5) - 1)",
)
START, END = date(2025, 3, 3), date(2025, 6, 30)


@pytest.fixture
def lake():
    rng = np.random.default_rng(2)
    days = pd.bdate_range("2024-11-01", "2025-07-15")
    with DuckDBLake(":memory:") as lake:
        lake.migrate()
        for i, name in enumerate(NAMES):
            own = days[i * 9 :]  # names list on different days
            close = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, len(own))))
            frame = pd.DataFrame(
                {
                    "ticker": name,
                    "timestamp": own,
                    "open": close * 1.001,
                    "high": close * 1.02,
                    "low": close * 0.98,
                    "close": close,
                    "adj_close": close * 0.99,
                    "volume": rng.integers(1_000, 90_000, len(own)).astype(float),
                }
            )
            lake.upsert_bars(frame, Interval.DAY_1)
        yield lake


@pytest.mark.parametrize("sampled", [True, False])
def test_reading_in_parts_gives_the_same_panels(lake, monkeypatch, sampled):
    monkeypatch.setattr(leaf_panels, "CHUNK_NAMES", 3)
    spans = pd.DataFrame(
        {
            "ticker": ["S0.US", "S1.US", "S1.US", *NAMES[2:]],
            "start_date": [date(2020, 1, 1)] * 2 + [date(2025, 5, 1)] + [date(2020, 1, 1)] * 5,
            "end_date": [None, date(2025, 4, 1), None, *[None] * 5],
        }
    )
    request = PanelRequest(NAMES, START, END, membership=spans)
    nodes = [parse_factor(f) for f in FORMULAS]
    dates = pd.bdate_range(START, END, freq="21B") if sampled else None
    for node, got in zip(nodes, leaf_panels.node_panels(nodes, lake, request, dates), strict=True):
        want = panel_from_lake(node, lake, request)
        want = want if dates is None else want.reindex(dates)
        pd.testing.assert_frame_equal(got, want, check_freq=False, check_names=False, rtol=1e-12)
        assert got.notna().any().any()


def test_the_market_tables_are_the_same_in_parts_and_from_the_cache(lake, tmp_path, monkeypatch):
    model = CostModelSettings(impact_model="sqrt_vol").build()
    whole = market_panel(lake, NAMES, START, END, cost_model=model)
    monkeypatch.setattr(vectorized, "_CHUNK_NAMES", 2)
    cache = MarketPanelCache(tmp_path / "market", keep=1)

    def load(end=END):
        return cached_market_panel(
            lake, NAMES, START, end, interval=Interval.DAY_1, cost_model=model, cache=cache
        )

    def same(a, b):
        for name in ("opens", "closes", "volumes", "price_factor"):
            pd.testing.assert_frame_equal(getattr(a, name), getattr(b, name), check_freq=False)
        assert a.stats.keys() == b.stats.keys() and a.asset_classes == b.asset_classes
        for name in a.stats:
            pd.testing.assert_frame_equal(a.stats[name], b.stats[name], check_freq=False)

    same(load(), whole)
    with monkeypatch.context() as patched:
        patched.setattr(market_cache, "market_panel", None)  # the second read is the cache
        same(load(), whole)

    # a changed bar is never served from before it changed
    lake.con.execute(
        "UPDATE bars SET close = close * 1.1, adj_close = adj_close * 1.1 WHERE ticker = 'S3.US'"
    )
    changed = load()
    assert not changed.closes["S3.US"].equals(whole.closes["S3.US"])
    # and the folder keeps no more than it was told
    load(date(2025, 6, 2))
    assert len(list((tmp_path / "market").iterdir())) == 1


def test_a_price_unit_learned_later_is_not_served_from_the_cache(lake, tmp_path):
    """The lake keeps London prices in pence. Once it knows that a share is
    in pence, its prices are read as pounds, also with a kept panel."""
    cache = MarketPanelCache(tmp_path, keep=2)

    def load():
        return cached_market_panel(
            lake, NAMES, START, END, interval=Interval.DAY_1, cost_model=None, cache=cache
        )

    before = load()
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES ('S3.US', 'equity', 'GBX')"
    )
    after = load()
    for name in ("opens", "closes"):
        old, new = getattr(before, name), getattr(after, name)
        pd.testing.assert_series_equal(new["S3.US"], old["S3.US"] * 0.01, check_freq=False)
        pd.testing.assert_series_equal(new["S4.US"], old["S4.US"], check_freq=False)
    pd.testing.assert_frame_equal(after.volumes, before.volumes, check_freq=False)


def test_a_torn_cache_file_reads_the_lake_again(lake, tmp_path):
    cache = MarketPanelCache(tmp_path, keep=2)

    def load():
        return cached_market_panel(
            lake, NAMES, START, END, interval=Interval.DAY_1, cost_model=None, cache=cache
        )

    first = load()
    (folder,) = tmp_path.iterdir()
    (folder / "opens.npy").write_bytes(b"torn")
    pd.testing.assert_frame_equal(load().opens, first.opens, check_freq=False)


def test_the_whole_test_bench_runs_on_a_small_lake(tmp_path):
    from tools.rank_test_bench import build_lake, run_whole

    build_lake(tmp_path, tickers=30, years=2.0)
    cold = run_whole(tmp_path, buckets=5, every=21)
    cached = run_whole(tmp_path, buckets=5, every=21)
    assert cold["seconds"] >= 0 and cached["peak_mb"] > 0
    assert len(list((tmp_path / "factor_panels" / "market").iterdir())) == 1
