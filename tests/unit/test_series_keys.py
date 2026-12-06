"""One canonical key per bar series: a ticker that differs from a stored
series only by case resolves to the stored key (S&P 500 run, delisted
members such as ``CSRA_OLD.US`` stored as ``CSRA_old.US``)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.bars import canonical_tickers
from stonks.store.lake import DuckDBLake
from tests.fixtures.universes import seed_daily_bars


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
