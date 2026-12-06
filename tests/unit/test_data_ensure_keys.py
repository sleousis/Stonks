"""DataEnsurer reads and writes the stored series key: a member that
differs from it only by case (``CSRA_OLD.US`` from the EODHD index
history, stored as ``CSRA_old.US`` by the backfill) never fails the
Parquet store's case guard."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.core.interval import Interval
from stonks.ingest.ensure import DataEnsurer, EnsureSettings
from stonks.store.lake import DuckDBLake
from tests.fixtures.universes import FakeListingSource, bars, seed_daily_bars

TODAY = date(2018, 7, 2)


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lk.migrate()
    yield lk
    lk.close()


def test_ensure_uses_the_stored_key_of_a_case_variant(lake):
    seed_daily_bars(lake, "CSRA_old.US", date(2017, 1, 2), date(2017, 12, 29))
    source = FakeListingSource(
        prices={"CSRA_old.US": bars("CSRA_old.US", date(2017, 1, 2), date(2018, 4, 3))}
    )
    ensurer = DataEnsurer(lake, source, EnsureSettings(overlap_bars=0), today=TODAY)
    report = ensurer.ensure(["CSRA_OLD.US"], date(2017, 6, 1), date(2018, 4, 3), Interval.DAY_1)
    assert report.tickers_failed == 0, report
    assert {t for t, *_ in source.price_calls} == {"CSRA_old.US"}
    assert lake.bar_store.series_tickers(Interval.DAY_1) == ["CSRA_old.US"]
    got = lake.get_prices("CSRA_old.US", date(2018, 1, 1), date(2018, 12, 31))
    assert len(got) > 0


def test_plan_reports_the_stored_key(lake):
    seed_daily_bars(lake, "NFX_old.US", date(2017, 1, 2), date(2018, 6, 29))
    source = FakeListingSource()
    ensurer = DataEnsurer(lake, source, EnsureSettings(), today=TODAY)
    plan = ensurer.plan(["NFX_OLD.US"], date(2017, 6, 1), date(2018, 6, 29))
    assert plan.up_to_date == ["NFX_old.US"] and not plan.gaps
