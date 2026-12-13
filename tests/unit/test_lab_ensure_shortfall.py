"""REQ-DATA-ENS-10: a data fetch that failed or missed tickers lets the lab
run go on with a warning that names them, and stops a strict run."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.ingest.ensure import DataEnsurer, EnsureSettings
from stonks.ingest.vendor_budget import VendorBudgetExhausted
from stonks.lab.dataset import LabDataset
from stonks.lab.ensure_shortfall import FETCH_FAILED, EnsureShortfall
from stonks.lab.preflight import PreflightError
from stonks.lab.runner import LabRunner
from stonks.lab.survival.base import SurvivalSuite
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.universes import FakeListingSource, bars
from tests.unit.test_lab_runner_preflight import _Objective, _Tuner

START, END = date(2024, 1, 1), date(2024, 6, 28)
GOOD = {"A.US": bars("A.US", date(2023, 6, 1), END)}


class _Broken:
    """An ensurer whose whole fetch fails."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def ensure(self, *args, **kwargs):
        raise self.error


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb")
    lk.migrate()
    yield lk
    lk.close()


def _run(lake, ensurer=None, universe=("A.US", "GONE.US"), **kw):
    runner = LabRunner(
        tuner=_Tuner(),
        objective=_Objective(),
        suite=SurvivalSuite([]),
        budget=1,
        data_ensurer=ensurer,
        **kw,
    )
    dataset = LabDataset(lake=lake, universe=list(universe), start=START, end=END, benchmark="none")
    return runner.run(BuyAndHold, dataset)


def _partial(lake) -> DataEnsurer:
    source = FakeListingSource(prices=GOOD, failing=["GONE.US"])
    return DataEnsurer(lake, source, EnsureSettings(max_workers=2), today=date(2025, 1, 1))


def _issue(result):
    return next(i for i in result.preflight.issues if i.code == "ensure_incomplete")


def test_a_partial_fetch_warns_with_the_tickers_it_missed(lake):
    issue = _issue(_run(lake, _partial(lake)))
    assert issue.severity == "warning"
    assert "GONE.US" in issue.message
    assert issue.details["failed"] == ["GONE.US"]
    assert issue.details["without_data"] == ["GONE.US"]


def test_a_partial_fetch_stops_a_strict_run(lake):
    with pytest.raises(PreflightError, match=r"ensure_incomplete.*GONE\.US"):
        _run(lake, _partial(lake), strict_preflight=True)


def test_a_whole_failed_fetch_warns_and_never_shows_the_raw_error(lake):
    _run(lake, _partial(lake))  # A.US is stored now
    issue = _issue(_run(lake, _Broken(RuntimeError("GET https://vendor/x?api_token=abc 500"))))
    assert issue.severity == "warning"
    assert FETCH_FAILED in issue.message and "vendor" not in issue.message
    assert issue.details["without_data"] == ["GONE.US"]


def test_a_spent_budget_says_so_in_its_own_words(lake):
    _run(lake, _partial(lake))
    issue = _issue(_run(lake, _Broken(VendorBudgetExhausted(500, 20))))
    assert "needs about 500 data calls and only 20 are left" in issue.message


def test_a_failed_fetch_with_nothing_stored_stops_the_run_and_says_why(lake):
    with pytest.raises(PreflightError) as caught:
        _run(lake, _Broken(RuntimeError("boom")))
    assert {i.code for i in caught.value.report.errors} == {"ensure_incomplete", "no_data"}


def test_the_warning_shows_even_with_the_preflight_off(lake):
    result = _run(lake, _partial(lake), preflight=False)
    assert [i.code for i in result.preflight.issues] == ["ensure_incomplete"]
    with pytest.raises(PreflightError):
        _run(lake, _partial(lake), preflight=False, strict_preflight=True)


def test_a_clean_fetch_adds_no_warning(lake):
    source = FakeListingSource(prices=GOOD)
    ensurer = DataEnsurer(lake, source, EnsureSettings(), today=date(2025, 1, 1))
    result = _run(lake, ensurer, universe=["A.US"])
    assert "ensure_incomplete" not in {i.code for i in result.preflight.issues}


def test_a_shortfall_from_an_earlier_job_is_reported(lake):
    _run(lake, _partial(lake))
    issue = _issue(_run(lake, shortfall=EnsureShortfall.of_error("No data source is set up.")))
    assert "No data source is set up" in issue.message
