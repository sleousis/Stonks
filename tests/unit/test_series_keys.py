"""One canonical key per bar series: a ticker that differs from a stored
series only by case resolves to the stored key (S&P 500 run, delisted
members such as ``CSRA_OLD.US`` stored as ``CSRA_old.US``)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.ingest.ensure import DataEnsurer, EnsureSettings
from stonks.store import bar_series
from stonks.store.bars import canonical_tickers
from stonks.store.lake import DuckDBLake
from stonks.universes.base import MembershipSpan
from stonks.universes.member_keys import default_member_key_resolver
from tests.fixtures.universes import FakeListingSource, seed_daily_bars

TODAY = date(2018, 7, 2)


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lk.migrate()
    yield lk
    lk.close()


def _instrument(lake, ticker: str, *, delisted: bool = False) -> None:
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": ticker, "exchange": "US", "is_delisted": delisted}])
    )


def test_series_tickers_lists_stored_keys(lake):
    seed_daily_bars(lake, "CSRA_old.US", date(2017, 1, 2), date(2017, 1, 6))
    seed_daily_bars(lake, "A.US", date(2017, 1, 2), date(2017, 1, 6))
    assert sorted(lake.bar_store.series_tickers(Interval.DAY_1)) == ["A.US", "CSRA_old.US"]
    assert lake.bar_store.series_tickers(Interval.HOUR_1) == []


def test_canonical_tickers_maps_case_variants_to_the_stored_series(lake):
    seed_daily_bars(lake, "CSRA_old.US", date(2017, 1, 2), date(2017, 1, 6))
    got = canonical_tickers(lake, ["CSRA_OLD.US", "A.US"], Interval.DAY_1)
    assert got == {"CSRA_OLD.US": "CSRA_old.US", "A.US": "A.US"}


def test_canonical_tickers_falls_back_to_the_instrument_key(lake):
    _instrument(lake, "NFX_old.US", delisted=True)
    got = canonical_tickers(lake, ["NFX_OLD.US", "NFX_old.US"], Interval.DAY_1)
    assert got == {"NFX_OLD.US": "NFX_old.US", "NFX_old.US": "NFX_old.US"}


def test_canonical_tickers_prefers_the_series_over_the_instrument(lake):
    _instrument(lake, "INFO_OLD1.US")
    seed_daily_bars(lake, "INFO_old1.US", date(2017, 1, 2), date(2017, 1, 6))
    assert canonical_tickers(lake, ["info_OLD1.US"], Interval.DAY_1) == {
        "info_OLD1.US": "INFO_old1.US"
    }


def test_an_exact_key_is_kept(lake):
    seed_daily_bars(lake, "abc.US", date(2017, 1, 2), date(2017, 1, 6))
    assert canonical_tickers(lake, ["abc.US"], Interval.DAY_1) == {"abc.US": "abc.US"}


def _count_listings(lake, monkeypatch) -> list[str]:
    """The intervals whose whole folder (or table) of series gets listed."""
    listed: list[str] = []
    store = lake.bar_store
    real = store.series_tickers

    def series_tickers(interval):
        listed.append(str(interval))
        return real(interval)

    monkeypatch.setattr(store, "series_tickers", series_tickers)
    return listed


@pytest.fixture
def parquet_lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend="parquet")
    lk.migrate()
    seed_daily_bars(lk, "CSRA_old.US", date(2017, 1, 2), date(2017, 1, 6))
    seed_daily_bars(lk, "A.US", date(2017, 1, 2), date(2017, 1, 6))
    yield lk
    lk.close()


def test_member_keys_come_from_a_complete_index_without_a_listing(parquet_lake, monkeypatch):
    seed_daily_bars(parquet_lake, "csra.US", date(2018, 1, 1), date(2018, 1, 5))
    listed = _count_listings(parquet_lake, monkeypatch)
    assert parquet_lake.bar_series_ready()
    spans = [MembershipSpan("CSRA_OLD.US", date(2017, 1, 1), None)]
    resolved = default_member_key_resolver().resolve(parquet_lake, spans, TODAY)
    assert [s.ticker for s in resolved.spans] == ["CSRA_old.US"]
    assert listed == []


def test_an_ensure_looks_the_stored_names_up_once(parquet_lake, monkeypatch):
    listed = _count_listings(parquet_lake, monkeypatch)
    ensurer = DataEnsurer(parquet_lake, FakeListingSource(), EnsureSettings(), today=TODAY)
    report = ensurer.ensure(["CSRA_OLD.US"], date(2017, 1, 2), date(2017, 1, 6))
    assert report.tickers_up_to_date == 1
    assert ensurer.asked == ("CSRA_old.US",)
    assert listed == []


def test_without_a_complete_index_the_member_lookup_lists_the_store(parquet_lake, monkeypatch):
    bar_series.set_ready(parquet_lake.con, False)
    listed = _count_listings(parquet_lake, monkeypatch)
    spans = [MembershipSpan("CSRA_OLD.US", date(2017, 1, 1), None)]
    resolved = default_member_key_resolver().resolve(parquet_lake, spans, TODAY)
    assert [s.ticker for s in resolved.spans] == ["CSRA_old.US"]
    assert listed == ["1d"]
