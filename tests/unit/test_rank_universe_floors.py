"""Floors of a ranking universe in one currency (REQ-LEAD-RANK-13): a
lowest price, market value and median 20-day traded value in euro, as
known on each rebalance day, applied before anything is ranked."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.screener import ScreenSpec, metric_ids
from stonks.screener.data import ScreenData
from stonks.universes import UniverseDefinition, UniverseStore, refresh_universe
from tests.fixtures.screener import END, seed_market

#: One euro buys 1.25 dollars all year.
EURUSD = 1.25


@pytest.fixture
def market(lake):
    seed_market(lake)
    lake.con.execute("UPDATE instruments SET currency = 'USD'")
    lake.upsert_fx_rates(
        pd.DataFrame(
            [
                {
                    "base_currency": "EUR",
                    "quote_currency": "USD",
                    "observation_date": date(2023, 12, 29),
                    "rate": EURUSD,
                    "source": "test",
                }
            ]
        )
    )
    # one block trade on the last day: CCC's mean jumps, its median does not
    close = 15.0
    lake.upsert_prices(
        pd.DataFrame(
            [
                {
                    "ticker": "CCC.US",
                    "date": date(2024, 12, 31),
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "adj_close": close,
                    "volume": 10_000_000,
                }
            ]
        )
    )
    return lake


def test_the_median_traded_value_is_a_registered_money_metric():
    assert "traded_value_median_20d" in metric_ids()


def test_the_median_ignores_one_block_trade(market):
    data = ScreenData(market, ["BBB.US", "CCC.US"], END)
    median = data.metric("traded_value_median_20d")
    mean = data.metric("dollar_volume_20d")
    assert median["BBB.US"] == pytest.approx(50.0 * 100_000)
    assert mean["CCC.US"] > 5 * median["CCC.US"]


def test_the_floors_compare_in_euro(market):
    data = ScreenData(market, ["BBB.US"], END, base_currency="EUR")
    assert data.metric("traded_value_median_20d")["BBB.US"] == pytest.approx(
        50.0 * 100_000 / EURUSD
    )
    assert data.metric("price")["BBB.US"] == pytest.approx(50.0 / EURUSD)


def _members(lake, uid: str, spec: dict) -> set[str]:
    UniverseStore(lake).save(UniverseDefinition(id=uid, kind="rule", spec=spec))
    refresh_universe(lake, uid, as_of=END)
    return set(lake.get_universe_membership(uid)["ticker"])


def test_a_name_below_a_floor_leaves_before_ranking(market):
    # The rule starts on the day of the block trade: a refresh ranks the names
    # on its rebalance days only, never on the day it runs.
    base = {"start": "2024-12-31", "base_currency": "EUR"}
    # 3 million euro a day: BBB trades 4 million, AAA and CCC about 1.2 to 1.6
    by_mean = _members(
        market, "by_mean", {**base, "filters": [{"metric": "dollar_volume_20d", "min": 3e6}]}
    )
    assert by_mean == {"BBB.US", "CCC.US"}
    by_median = _members(
        market,
        "by_median",
        {**base, "filters": [{"metric": "traded_value_median_20d", "min": 3e6}]},
    )
    assert by_median == {"BBB.US"}
    # 2e8 dollars of market value is 1.6e8 euro
    assert _members(
        market, "cap_in", {**base, "filters": [{"metric": "market_cap", "min": 1.5e8}]}
    ) == {"AAA.US"}
    assert not _members(
        market, "cap_out", {**base, "filters": [{"metric": "market_cap", "min": 1.7e8}]}
    )
    # 45 euro is 56.25 dollars: BBB at 50 dollars is 40 euro and fails
    assert not _members(market, "price", {**base, "filters": [{"metric": "price", "min": 45.0}]})


def test_a_floor_reads_only_what_was_known_on_each_rebalance_day(market):
    # AAA rises from 10 to 20 dollars: above 12 euro (15 dollars) only from mid year
    spec = ScreenSpec(filters=[{"metric": "price", "min": 12.0}], base_currency="EUR")
    early = ScreenData(market, ["AAA.US"], date(2024, 3, 1), base_currency="EUR")
    late = ScreenData(market, ["AAA.US"], END, base_currency="EUR")
    assert early.metric("price")["AAA.US"] < 12.0 < late.metric("price")["AAA.US"]
    members = _members(
        market,
        "rising_price",
        {"start": "2024-03-01", "rebalance": "monthly", **spec.model_dump(exclude_none=True)},
    )
    assert {"AAA.US", "BBB.US"} <= members
    spans = market.get_universe_membership("rising_price")
    aaa = spans[spans["ticker"] == "AAA.US"]
    assert pd.Timestamp(aaa["start_date"].min()).date() > date(2024, 3, 1)
