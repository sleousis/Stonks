"""A reused ticker (universes/member_series.py): an index member whose
key now holds a later company's bars. The backtest never trades those bars
as the member, the lab finds the spans once per run and the preflight
says so (``reused_ticker``)."""

from __future__ import annotations

import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Portfolio
from stonks.lab.backtesting import backtest_config, run_backtest
from stonks.lab.dataset import LabDataset
from stonks.lab.preflight import run_preflight
from stonks.lab.universe_data import prepare_dataset
from stonks.store.lake import DuckDBLake
from tests.integration.test_backtester_membership import _BuyEverything

UNIVERSE_ID = "idx"
DAYS = [d.date() for d in pd.bdate_range("2026-01-05", periods=90)]
#: R.US's series starts here: a later company took the symbol
LATER = DAYS[60]


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb")
    lk.migrate()
    rows = [
        {
            "ticker": t,
            "date": d,
            "open": 10.0,
            "high": 10.5,
            "low": 9.5,
            "close": 10.0,
            "adj_close": 10.0,
            "volume": 1e6,
        }
        for t, first in (("A.US", DAYS[0]), ("R.US", LATER))
        for d in DAYS
        if d >= first
    ]
    lk.upsert_prices(pd.DataFrame(rows))
    lk.upsert_universe_membership(
        pd.DataFrame(
            [
                {"universe_id": UNIVERSE_ID, "ticker": "A.US", "start_date": DAYS[0]},
                {"universe_id": UNIVERSE_ID, "ticker": "R.US", "start_date": DAYS[0]},
            ]
        )
    )
    yield lk
    lk.close()


def _dataset(lake) -> LabDataset:
    return LabDataset(
        lake=lake,
        universe=["A.US", "R.US"],
        start=DAYS[0],
        end=DAYS[-1],
        universe_id=UNIVERSE_ID,
        benchmark="none",
    )


def _bought(broker, ticker: str) -> bool:
    return any(f.ticker == ticker and f.side == "buy" for f in broker.fills)


def test_the_engine_never_trades_a_reused_tickers_later_bars(lake):
    broker = SimulatedBroker(Portfolio(cash=1e6))
    cfg = BacktestConfig(
        start=DAYS[0], end=DAYS[-1], universe=["A.US", "R.US"], universe_id=UNIVERSE_ID
    )
    Backtester([_BuyEverything()], broker, lake, cfg).run()
    assert _bought(broker, "A.US")
    assert not _bought(broker, "R.US")


def test_an_empty_reused_list_trusts_every_span(lake):
    broker = SimulatedBroker(Portfolio(cash=1e6))
    cfg = BacktestConfig(
        start=DAYS[0],
        end=DAYS[-1],
        universe=["A.US", "R.US"],
        universe_id=UNIVERSE_ID,
        reused_members=(),
    )
    Backtester([_BuyEverything()], broker, lake, cfg).run()
    assert _bought(broker, "R.US")


def test_the_lab_finds_the_reused_spans_once_and_passes_them_on(lake):
    ds, _ = prepare_dataset(_dataset(lake))
    assert [r.ticker for r in ds.reused_members or ()] == ["R.US"]
    assert backtest_config(ds, ds.full_window).reused_members == ds.reused_members
    report = run_backtest(_BuyEverything(), ds, ds.full_window)
    assert "R.US" not in {t.ticker for t in report.trades}


def test_preflight_names_the_reused_tickers(lake):
    report = run_preflight(_dataset(lake))
    issue = next(i for i in report.issues if i.code == "reused_ticker")
    assert issue.severity == "warning"
    assert issue.details["tickers"] == ["R.US"]
    assert "R.US" in issue.message and str(LATER) in issue.message
