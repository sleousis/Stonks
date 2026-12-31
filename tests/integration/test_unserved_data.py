"""A source asked for data it does not have says so: the run is not a good
one, and no day counts as fetched."""

from __future__ import annotations

import json
from datetime import date

import pytest

from stonks.core.interval import Interval
from stonks.ingest.ensure import DataEnsurer
from stonks.ingest.ensure_settings import EnsureSettings
from stonks.ingest.metadata_bundle import MetadataBundle
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.schemas import FinancialStatementsBundle, TickerProfile
from stonks.ingest.sources.base import DataSource, UnsupportedCapabilityError
from stonks.ingest.sources.yahoo import YahooDataSource
from tests.contract.sources.kit import source_classes


class _Plain(DataSource):
    source_id = "plain"

    def list_tickers(self, exchange):
        return []

    def fetch_prices(self, ticker, since=None, until=None):
        return []

    def fetch_fundamentals(self, ticker):
        return FinancialStatementsBundle()


class _Partial(_Plain):
    source_id = "partial"
    serves_parts = frozenset({"profile", "splits"})

    def fetch_metadata(self, ticker):
        return MetadataBundle(profile=TickerProfile(id=ticker, name="A Co"))


def test_what_the_seam_does_not_serve_is_an_error():
    for ask in (
        lambda s: s.fetch_metadata("A.US"),
        lambda s: s.fetch_intraday_bars("A.US", Interval.HOUR_1),
        lambda s: s.fetch_macro_indicator("USA", "real_gdp_total"),
        lambda s: s.list_macro_indicators(),
    ):
        with pytest.raises(UnsupportedCapabilityError, match="plain"):
            ask(_Plain())


def test_hourly_bars_nobody_serves_are_not_recorded_as_fetched(lake):
    report = DataEnsurer(
        lake, _Plain(), EnsureSettings(plans={"plain": "all_in_one"}), today=date(2025, 7, 1)
    ).ensure(["A.US"], date(2025, 6, 2), date(2025, 6, 6), Interval.HOUR_1)
    assert (report.tickers_fetched, report.tickers_failed) == (0, 1)
    assert lake.count_rows("bar_fetch_ranges") == 0


def test_a_macro_series_the_source_does_not_have_fails_the_run(lake):
    result = IngestPipeline(source=YahooDataSource(), lake=lake).run_macro_indicators(
        ["DEU"], ["real_gdp_total"]
    )
    assert (result.status, result.tickers_failed) == ("error", 1)
    assert result.failed == ("DEU:real_gdp_total",)


def test_a_part_the_source_does_not_have_is_a_warning_on_the_run(lake):
    pipeline = IngestPipeline(source=_Partial(), lake=lake)
    result = pipeline.run_metadata(["A.US", "B.US"], ["profile", "news"])
    assert result.tickers_failed == 0
    [stored] = lake.sql("SELECT quality_json FROM ingest_runs")["quality_json"]
    quality = json.loads(stored)
    assert quality["warning_details"] == [
        {
            "ticker": "",
            "code": "not_served",
            "count": 1,
            "detail": "partial does not serve news",
        }
    ]


def test_a_run_for_parts_the_source_has_none_of_fails(lake):
    pipeline = IngestPipeline(source=_Partial(), lake=lake)
    for result in (
        pipeline.run_metadata(["A.US"], ["news"]),
        pipeline.run_company_data(["A.US"], ["news", "insiders"]),
    ):
        assert result.status == "error" and result.failed == ("A.US",)


def test_every_source_with_company_data_says_which_parts():
    for source_id, cls in source_classes().items():
        gives = cls.fetch_metadata is not DataSource.fetch_metadata
        assert (cls.serves_parts is not None) == gives, source_id
