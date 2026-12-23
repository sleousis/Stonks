"""SEC statement figures as filed, through the pipeline into the lake and
read back point in time (REQ-LEAD-HIST-8, P12). Hermetic: the fixtures of
tests/unit/test_sec_company_facts.py."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.sources.edgar import EdgarDataSource
from stonks.store.filed_facts import as_filed_values
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake
from tests.unit.test_sec_company_facts import AGENT, _Session


@pytest.fixture
def lake(tmp_path):
    db = DuckDBLake(tmp_path / "lake.duckdb")
    db.migrate()
    yield db
    db.close()


def _pipeline(lake: DuckDBLake) -> IngestPipeline:
    source = EdgarDataSource(user_agent=AGENT, session=_Session(), sleep=lambda s: None)
    return IngestPipeline(source, lake)


def _net_income(view) -> list[float]:
    frame = as_filed_values(view.get_filed_facts(["AAPL.US"], line_items=["net_income"]))
    return frame["value"].tolist()


def test_filed_facts_land_once_with_their_versions(lake):
    pipe = _pipeline(lake)
    result = pipe.run_filed_facts(["AAPL.US", "NOPE.US"])
    assert (result.tickers_ok, result.tickers_failed) == (1, 1)
    stored = lake.get_filed_facts(["AAPL.US"])
    assert len(stored) == 6
    assert set(stored["source"]) == {"edgar"}
    # a re-run stores nothing twice
    pipe.run_filed_facts(["AAPL.US"])
    assert len(lake.get_filed_facts(["AAPL.US"])) == 6

    income = lake.get_filed_facts(["AAPL.US"], line_items=["net_income"])
    assert income["version"].tolist() == [1, 2]
    assert income["accession_number"].tolist() == [
        "0000320193-26-000013",
        "0000320193-26-000017",
    ]
    assets = lake.get_filed_facts(["AAPL.US"], line_items=["total_assets"])
    assert assets["period_start"].isna().all()
    assert assets["period_end"].tolist() == [date(2025, 9, 27)]


def test_a_correction_is_never_seen_by_an_earlier_decision(lake):
    _pipeline(lake).run_filed_facts(["AAPL.US"])
    # first filed 2026-05-01, corrected 2026-06-15 (no acceptance time stored:
    # each counts from the day after its filing date)
    assert _net_income(PointInTimeLake(lake, datetime(2026, 5, 1))) == []
    assert _net_income(PointInTimeLake(lake, datetime(2026, 5, 2))) == [24780000000]
    assert _net_income(PointInTimeLake(lake, datetime(2026, 6, 15))) == [24780000000]
    assert _net_income(PointInTimeLake(lake, datetime(2026, 6, 16))) == [24680000000]
    assert _net_income(lake) == [24680000000]


def test_an_accepted_filing_counts_from_its_acceptance(lake):
    _pipeline(lake).run_filed_facts(["AAPL.US"])

    def quarter(view) -> list[float]:
        frame = view.get_filed_facts(["AAPL.US"], line_items=["revenue"])
        return frame.loc[frame["period_end"] == date(2026, 6, 27), "value"].tolist()

    # accepted 2026-07-31 10:01 UTC
    assert quarter(PointInTimeLake(lake, datetime(2026, 7, 30))) == []
    assert quarter(PointInTimeLake(lake, datetime(2026, 7, 31))) == [94036000000]


def test_an_intraday_decision_sees_a_filing_only_from_its_acceptance_time(lake):
    """Loaded history read by intraday decisions (REQ-LEAD-HIST-9): the
    quarter accepted 2026-07-31 10:01:02 is unseen by the minute bar that
    closes at 10:01 and seen by the one after."""
    from stonks.core.interval import Interval

    _pipeline(lake).run_filed_facts(["AAPL.US"])

    def quarter(at: datetime) -> list[float]:
        view = PointInTimeLake(lake, at, decision_interval=Interval.MIN_1)
        frame = view.get_filed_facts(["AAPL.US"], line_items=["revenue"])
        return frame.loc[frame["period_end"] == date(2026, 6, 27), "value"].tolist()

    assert quarter(datetime(2026, 7, 31, 10, 0)) == []
    assert quarter(datetime(2026, 7, 31, 10, 1, 2)) == [94036000000]


def test_a_correction_filed_by_date_is_unseen_all_day_by_intraday_decisions(lake):
    """A correction with only a filing date (2026-06-15) counts from the
    next day, even for a decision late on the filing day (REQ-LEAD-HIST-9)."""
    from stonks.core.interval import Interval

    _pipeline(lake).run_filed_facts(["AAPL.US"])
    late = PointInTimeLake(lake, datetime(2026, 6, 15, 23, 59), decision_interval=Interval.MIN_1)
    assert _net_income(late) == [24780000000]
    early = PointInTimeLake(lake, datetime(2026, 6, 16, 0, 1), decision_interval=Interval.MIN_1)
    assert _net_income(early) == [24680000000]
