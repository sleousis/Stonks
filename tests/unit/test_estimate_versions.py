"""Stored analyst estimates (REQ-LEAD-HIST-5, P12).

Each refresh of the estimates keeps a version stamped with the time Stonks
first saw it, and a factor on estimates has no value before the first
stored version."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.factors.library.estimates import eps_estimate_revision
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake

FIRST = datetime(2026, 12, 1, 22)
SECOND = datetime(2026, 12, 8, 22)


def _row(current: float, before: float = 2.0) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "ticker": "A.US",
                "period_end": date(2027, 12, 31),
                "period_relative": "current_year",
                "eps_estimate_avg": current,
                "eps_trend_current": current,
                "eps_trend_30d_ago": before,
            }
        ]
    )


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    db.upsert_analyst_forecasts(_row(2.2), known_at=FIRST)
    db.upsert_analyst_forecasts(_row(2.4), known_at=SECOND)
    yield db
    db.close()


def test_each_refresh_keeps_a_version(lake):
    versions = lake.get_analyst_forecast_versions("A.US")
    assert list(versions["eps_estimate_avg"]) == [2.2, 2.4]
    assert list(pd.to_datetime(versions["known_at"])) == [pd.Timestamp(FIRST), pd.Timestamp(SECOND)]
    # the latest view is still the table itself
    current = lake.sql("SELECT eps_estimate_avg FROM analyst_forecasts")
    assert list(current["eps_estimate_avg"]) == [2.4]


def test_the_same_estimates_again_add_no_version(lake):
    lake.upsert_analyst_forecasts(_row(2.4), known_at=datetime(2026, 12, 15))
    assert len(lake.get_analyst_forecast_versions("A.US")) == 2


def test_a_read_takes_the_version_seen_by_then(lake):
    assert lake.get_analyst_forecasts_as_of("A.US", datetime(2026, 11, 30)).empty
    mid = lake.get_analyst_forecasts_as_of("A.US", datetime(2026, 12, 5))
    assert list(mid["eps_estimate_avg"]) == [2.2]
    late = lake.get_analyst_forecasts_as_of("A.US", datetime(2026, 12, 9))
    assert list(late["eps_estimate_avg"]) == [2.4]
    assert lake.first_estimate_seen() == FIRST


def test_an_estimate_factor_has_no_value_before_the_first_version(lake):
    before = PointInTimeLake(lake, datetime(2026, 11, 20), decision_interval=Interval.DAY_1)
    assert eps_estimate_revision(before, "A.US", datetime(2026, 11, 20)) is None
    after = PointInTimeLake(lake, datetime(2026, 12, 9), decision_interval=Interval.DAY_1)
    assert eps_estimate_revision(after, "A.US", datetime(2026, 12, 9)) == pytest.approx(0.2)


def test_the_estimate_factor_is_in_the_library():
    from stonks.factors.registry import get_factor

    factor = get_factor("eps_estimate_revision")
    assert factor.tables == ("analyst_forecasts",)
