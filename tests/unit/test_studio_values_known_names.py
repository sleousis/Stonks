"""The preview names come from the names known on the day, also without a
stored universe (REQ-FLOW-LIVE-9)."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from stonks.app.studio_values import known_names
from stonks.core.interval import Interval


def _daily(ticker: str, start: date, n: int) -> pd.DataFrame:
    days = [start + timedelta(days=i) for i in range(n)]
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": days,
            "open": 10.0,
            "high": 10.0,
            "low": 10.0,
            "close": 10.0,
            "adj_close": 10.0,
            "volume": 10,
        }
    )


def _instrument(lake, ticker: str, asset_class: str = "equity") -> None:
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class) VALUES (?, ?)", [ticker, asset_class]
    )


def test_only_names_with_a_bar_by_the_day_are_known(lake):
    for ticker in ("OLD.US", "GONE.US", "LATER.US", "NONE.US"):
        _instrument(lake, ticker)
    _instrument(lake, "BTC-USD.CC", "crypto")
    lake.upsert_prices(_daily("OLD.US", date(2024, 1, 2), 400))
    # listed early and left before the day: still a name the strategy could
    # have chosen then, so it stays in (no survivorship)
    lake.upsert_prices(_daily("GONE.US", date(2024, 1, 2), 30))
    lake.upsert_prices(_daily("LATER.US", date(2024, 9, 1), 30))
    lake.upsert_prices(_daily("BTC-USD.CC", date(2024, 1, 2), 30))

    names = known_names(lake, ["equity"], date(2024, 6, 3), Interval.DAY_1)

    assert names == ["GONE.US", "OLD.US"]


def test_the_asset_classes_choose_the_names(lake):
    _instrument(lake, "A.US")
    _instrument(lake, "BTC-USD.CC", "crypto")
    lake.upsert_prices(_daily("A.US", date(2024, 1, 2), 5))
    lake.upsert_prices(_daily("BTC-USD.CC", date(2024, 1, 2), 5))

    assert known_names(lake, ["crypto"], date(2024, 2, 1), Interval.DAY_1) == ["BTC-USD.CC"]
    assert known_names(lake, ["equity", "crypto"], date(2024, 2, 1), Interval.DAY_1) == [
        "A.US",
        "BTC-USD.CC",
    ]


def test_an_empty_lake_knows_no_names(lake):
    assert known_names(lake, ["equity"], date(2024, 2, 1), Interval.DAY_1) == []
