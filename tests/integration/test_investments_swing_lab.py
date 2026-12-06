"""``investments_swing`` through the lab on bars ingested from a
``FakeDataSource`` (design 7, INTEGRATION): the playbook default and the
classic preset each tune, fit and pass through the survival suite, and the
best params keep their preset, so a registered run reloads as it ran."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.app.lab import LabRunRequest, execute_lab_run
from stonks.app.strategies import StrategyRef
from stonks.config import Settings
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import FinancialStatementsBundle, RawPriceBar
from stonks.ingest.sources.base import DataSource
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples._swing_presets import new_switch_classic
from stonks.strategies.examples.investments_swing import InvestmentsSwing
from tests.unit.test_investments_swing_golden import _path

SWING = "stonks.strategies.examples.investments_swing:InvestmentsSwing"
TICKERS = tuple(f"F{i}.US" for i in range(6))
DAYS = pd.bdate_range("2023-01-02", periods=900)


class FakeDataSource(DataSource):
    source_id = "fake"

    def __init__(self, prices: dict[str, list[RawPriceBar]]) -> None:
        self._prices = prices

    def list_tickers(self, exchange: str) -> list[str]:
        return sorted(self._prices)

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        return list(self._prices.get(ticker, []))

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        return FinancialStatementsBundle()


def _bars(ticker: str, closes: np.ndarray, vols: np.ndarray, rng) -> list[RawPriceBar]:
    spread = np.abs(rng.normal(0.0, 0.008, len(closes))) + 0.002
    opens = np.concatenate([[closes[0]], closes[:-1]])
    return [
        RawPriceBar(
            ticker=ticker,
            date=d.date(),
            open=float(o),
            high=float(max(o, c) * (1 + s)),
            low=float(min(o, c) * (1 - s)),
            close=float(c),
            adj_close=float(c),
            volume=int(v),
        )
        for d, o, c, v, s in zip(DAYS, opens, closes, vols, spread, strict=True)
    ]


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    db = DuckDBLake(tmp_path_factory.mktemp("swing_lab") / "lake.duckdb")
    db.migrate()
    rng = np.random.default_rng(7)
    prices: dict[str, list[RawPriceBar]] = {}
    for i, t in enumerate(TICKERS):
        closes, vols = _path(rng, len(DAYS), 30.0 + 9 * i)
        prices[t] = _bars(t, closes, vols, rng)
    spy, spy_vol = _path(rng, len(DAYS), 400.0)
    prices["SPY.US"] = _bars("SPY.US", spy, spy_vol * 50, rng)
    result = IngestPipeline(source=FakeDataSource(prices), lake=db).run_prices(
        sorted(prices), since=DAYS[0].date()
    )
    assert result.tickers_ok == len(prices)
    yield db
    db.close()


def _request(params: dict) -> LabRunRequest:
    return LabRunRequest(
        strategy=StrategyRef(class_path=SWING, params=params),
        universe=list(TICKERS),
        start=date(2024, 3, 1),
        end=DAYS[-1].date(),
        tuner="random",
        budget=1,
        grid_size=1,
        survival_tests=["oos"],
        cost_model="zero",
    )


@pytest.mark.parametrize(
    ("params", "preset"),
    [
        ({"min_rs_rank": 50.0, "vol_mult": 1.3}, "playbook"),
        ({"rule_preset": "classic", "min_rs_rank": 50.0, "vol_mult": 1.3}, "classic"),
    ],
    ids=["playbook", "classic"],
)
def test_a_lab_run_keeps_the_preset(lake, params, preset):
    view = execute_lab_run(
        Settings(), InvestmentsSwing, _request(params), lake=lake, fixed_params=params
    ).view()
    assert view.verdict in ("pass", "fail")
    assert [r.test_id for r in view.survival_reports] == ["oos"]
    best = view.best_params
    assert best["rule_preset"] == preset
    reloaded = InvestmentsSwing(best)
    assert reloaded.params == InvestmentsSwing(reloaded.params).params
    if preset == "classic":
        # the two tuned discipline knobs may move; every other new rule stays off
        tuned = {p.name for p in InvestmentsSwing.parameter_spec() if p.tunable}
        for name, value in new_switch_classic().items():
            if name not in tuned:
                assert reloaded.params[name] == value, name
    else:
        assert reloaded._engine == "playbook"
