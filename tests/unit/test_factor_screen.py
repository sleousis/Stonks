"""Screen metrics as factors (REQ-LEAD-RANK-2): one number for a screen, a
tear sheet and a strategy, known on its day."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.factors.engine import PanelRequest
from stonks.factors.panels import FactorEngine
from stonks.factors.registry import factor_sets, get_factor
from stonks.screener import ScreenSpec, run_screen
from stonks.screener.registry import all_metrics
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake
from tests.fixtures.screener import END, seed_market

NAMES = ("AAA.US", "BBB.US", "CCC.US")
AT = datetime(END.year, END.month, END.day)


@pytest.fixture(scope="module")
def lake():
    with DuckDBLake(Path(":memory:")) as lake:
        lake.migrate()
        seed_market(lake)
        yield lake


def test_every_metric_with_a_reason_is_a_factor():
    ids = factor_sets()["screen"]
    assert {"pe_ratio", "roe", "from_high_52w", "return_12m"} <= set(ids)
    # a share price and the days to an event say nothing by themselves, and
    # setups are factors already
    assert {m.id for m in all_metrics()} - set(ids) == {
        "price",
        "days_to_earnings",
        "days_to_ex_dividend",
    } | {m.id for m in all_metrics() if m.id.startswith("setup_")}
    assert get_factor("pe_ratio").direction == -1 and get_factor("roe").direction == 1


@pytest.mark.parametrize("metric", factor_sets()["screen"])
def test_the_factor_is_the_number_the_screen_shows(lake, metric):
    result = run_screen(lake, ScreenSpec(columns=[metric], base_currency="USD"), END)
    shown = {r.ticker: r.values[metric] for r in result.rows if r.values[metric] is not None}
    factor = get_factor(metric)
    assert factor.values_at(lake, NAMES, AT) == pytest.approx(shown)
    assert factor.values_at(PointInTimeLake(lake, AT), NAMES, AT) == pytest.approx(shown)
    dates = pd.DatetimeIndex([AT])
    panel = factor.panel(lake, PanelRequest(NAMES, END - timedelta(days=5), END), dates)
    assert panel.loc[AT].dropna().to_dict() == pytest.approx(shown)


def test_an_intraday_decision_reads_the_day_before(lake):
    noon = AT + timedelta(hours=12)
    factor = get_factor("return_1m")
    before = factor.values_at(lake, NAMES, AT - timedelta(days=1))
    assert factor.values_at(lake, NAMES, noon, Interval.parse("1m")) == pytest.approx(before)
    assert before != pytest.approx(factor.values_at(lake, NAMES, AT))


def test_metrics_of_one_group_share_one_read(lake, monkeypatch):
    from stonks.factors.library import screen

    reads = []
    real = screen._read
    monkeypatch.setattr(screen, "_read", lambda *a: reads.append(a) or real(*a))
    engine = FactorEngine(lake)
    request = PanelRequest(NAMES, END - timedelta(days=10), END)
    dates = pd.DatetimeIndex([AT])
    for name in ("pe_ratio", "roe", "net_margin"):
        engine.panel(get_factor(name), request, dates)
    assert len(reads) == 1


@pytest.mark.parametrize("name", ["beta", "ranking"])
def test_a_kept_panel_goes_when_an_older_or_benchmark_bar_changes(name):
    """A metric reads a year of bars before its day, and beta reads the
    benchmark's, so a change of either makes a kept panel stale."""
    from stonks.factors.cache import MemoryPanelCache
    from stonks.factors.ranking import RankingFactor, RankingSpec
    from tests.fixtures.screener import seed_path

    factor = get_factor("beta")
    if name == "ranking":
        factor = RankingFactor(
            RankingSpec.model_validate({"root": {"children": [{"factor": "beta"}]}})
        )
    with DuckDBLake(Path(":memory:")) as lake:
        lake.migrate()
        seed_market(lake)
        cache = MemoryPanelCache(8)
        request = PanelRequest(NAMES, END - timedelta(days=5), END)
        dates = pd.DatetimeIndex([AT])
        assert FactorEngine(lake, cache).panel(factor, request, dates).isna().all(axis=None)
        seed_path(lake, "SPY.US", 100.0, 130.0)
        first = FactorEngine(lake, cache).panel(factor, request, dates)
        assert first.notna().any(axis=None)
        lake.con.execute(
            "UPDATE bars SET close = close * 1.5, adj_close = adj_close * 1.5"
            " WHERE ticker = 'AAA.US' AND timestamp BETWEEN ? AND ?",
            [AT - timedelta(days=200), AT - timedelta(days=195)],
        )
        again = FactorEngine(lake, cache).panel(factor, request, dates)
        assert not again.equals(first)
        assert again.equals(FactorEngine(lake).panel(factor, request, dates))
