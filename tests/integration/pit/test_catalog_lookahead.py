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
from tests.fixtures.planted_lake import DATES, TICKERS, build_lake
from tests.integration.pit.test_catalog_decisions import (
    CATALOG,
    FIT,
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
    if interval.is_intraday:
        dataset = LabDataset(
            request.getfixturevalue("minutes"),
            list(MINUTE_TICKERS),
            SESSIONS[0],
            SESSIONS[-1],
            train_end=SESSIONS[1],
            interval=interval,
        )
    else:
        lake = request.getfixturevalue("daily")
        dataset = LabDataset(lake, list(TICKERS), DATES[0].date(), DATES[-1].date(), train_end=FIT)
    strategy = factory()
    dataset = dataset.for_strategy(strategy)
    test = build_survival_test("lookahead", preset_options("quick")["lookahead"])
    report = test.run(strategy, dataset)
    assert report.metrics["lookahead_mismatches"] == 0, report.notes
    assert report.metrics["random_signals"] == 0, report.notes
    assert report.passed or name in QUIET, report.notes
