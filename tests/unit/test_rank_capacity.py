"""The money at which a ranked book's costs double (REQ-LEAD-RANK-15)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.costs import AssetClassCostModel, CostModelSettings, FixedCostModel
from stonks.lab.capacity import _yearly_cost, cost_doubling_cash
from stonks.lab.rank_test import RankTestOptions, bucket_targets, rank_test
from stonks.lab.vectorized import MarketPanel, decision_rows

DAYS = pd.bdate_range("2024-01-02", periods=120)
TICKERS = [f"C{i:02d}.US" for i in range(10)]


@pytest.fixture(scope="module")
def panel() -> MarketPanel:
    rng = np.random.default_rng(5)
    closes = pd.DataFrame(
        100.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, (len(DAYS), len(TICKERS))), axis=0)),
        index=DAYS,
        columns=TICKERS,
    )
    opens = closes.shift(1).fillna(closes.iloc[0])
    volumes = pd.DataFrame(20_000.0, index=DAYS, columns=TICKERS)
    return MarketPanel(opens=opens, closes=closes, volumes=volumes)


def _weights(panel: MarketPanel) -> pd.DataFrame:
    rows = decision_rows(panel.closes.index, 10)
    scores = pd.DataFrame(
        np.random.default_rng(9).normal(size=(len(rows), len(TICKERS))),
        index=rows,
        columns=TICKERS,
    )
    books, _ = bucket_targets(scores, 5, 5)
    return books[-1]


def _impact() -> AssetClassCostModel:
    return CostModelSettings.realistic().build()


def test_costs_double_at_the_amount_the_search_names(panel):
    weights = _weights(panel)
    model = _impact()
    cap = cost_doubling_cash(panel, weights, cost_model=model, cash=100_000.0)
    assert cap.doubling_cash is not None and cap.doubling_cash > 100_000.0
    at = _yearly_cost(panel, weights, model, cap.doubling_cash)
    below = _yearly_cost(panel, weights, model, cap.doubling_cash / 1.3)
    assert at >= 2 * cap.tested_cost
    assert below < 2 * cap.tested_cost
    assert "double" in cap.note


def test_a_cost_model_without_impact_never_doubles(panel):
    cap = cost_doubling_cash(
        panel, _weights(panel), cost_model=FixedCostModel(slippage_bps=10.0), cash=100_000.0
    )
    assert cap.doubling_cash is None
    assert "do not double" in cap.note


def test_no_costs_at_all_has_nothing_to_double(panel):
    cap = cost_doubling_cash(panel, _weights(panel), cost_model=None, cash=100_000.0)
    assert cap.doubling_cash is None
    assert cap.tested_cost == 0.0


def test_every_rank_test_states_its_capacity(panel):
    rows = decision_rows(panel.closes.index, 10)
    scores = pd.DataFrame(
        np.random.default_rng(2).normal(size=(len(rows), len(TICKERS))),
        index=rows,
        columns=TICKERS,
    )
    result = rank_test(
        scores,
        panel,
        options=RankTestOptions(n_buckets=5, cash=100_000.0),
        cost_model=_impact(),
    )
    assert result.capacity is not None
    assert result.capacity.tested_cash == 100_000.0
    assert result.capacity.doubling_cash is not None
    assert result.to_dict()["capacity"]["doubling_cash"] == pytest.approx(
        result.capacity.doubling_cash
    )
