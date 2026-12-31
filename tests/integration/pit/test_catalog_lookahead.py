"""Every catalogued strategy passes the look-ahead check every lab preset
runs (REQ-LAB-SURV-18, P12).

The check now judges every lab run, so an honest strategy it accuses would
fail everywhere. The lake is the planted one: its prices jump after the
decision day, so a strategy that read them would answer differently.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from stonks.lab.dataset import LabDataset
from stonks.lab.survival.registry import build_survival_test, preset_options
from stonks.store.lake import DuckDBLake
from tests.fixtures.planted_lake import DATES, N_PAST, TICKERS, D, build_lake
from tests.integration.pit.test_catalog_decisions import (
    CATALOG,
    MINUTE_TICKERS,
    QUIET,
    SESSIONS,
    _factory,
    _interval,
    _minutes,
)


@pytest.fixture(scope="module")
def daily() -> Iterator[DuckDBLake]:
    lake = build_lake(True)
    yield lake
    lake.close()


@pytest.fixture(scope="module")
def minutes() -> Iterator[DuckDBLake]:
    lake = _minutes(True)
    yield lake
    lake.close()


@pytest.mark.parametrize("name", sorted(CATALOG))
def test_no_catalogued_strategy_is_accused(name: str, request) -> None:
    factory = _factory(name)
    interval = _interval(factory)
    strategy = factory()
    if interval.is_intraday:
        lake, names = request.getfixturevalue("minutes"), MINUTE_TICKERS
        start, train_end, end = SESSIONS[0], SESSIONS[1], SESSIONS[-1]
    else:
        lake, names = request.getfixturevalue("daily"), TICKERS
        # 60 decisions up to the last one before the jump, after the embargo
        fit = N_PAST - 61 - int(strategy.label_horizon_bars)
        start, train_end, end = DATES[0].date(), DATES[fit].date(), D.date()
    dataset = LabDataset(lake, list(names), start, end, train_end=train_end, interval=interval)
    dataset = dataset.with_sessions().for_strategy(strategy)
    test = build_survival_test("lookahead", preset_options("quick")["lookahead"])
    report = test.run(strategy, dataset)
    assert report.metrics["lookahead_mismatches"] == 0, report.notes
    assert report.metrics["random_signals"] == 0, report.notes
    assert report.passed or name in QUIET, report.notes
