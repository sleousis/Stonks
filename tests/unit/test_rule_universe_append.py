"""Open-ended weekly and monthly rule universes evaluate only real
rebalance dates and only append new periods (REQ-UNIV-SET-6, P12)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.universes import UniverseDefinition, UniverseStore, refresh_universe
from stonks.universes.providers.rule import rebalance_dates
from tests.fixtures.universes import seed_daily_bars


def _day(value) -> date | None:
    return None if value is None or pd.isna(value) else pd.Timestamp(value).date()


def _spans(lake, universe_id: str) -> set[tuple[str, date, date | None]]:
    df = lake.get_universe_membership(universe_id)
    return {(r.ticker, _day(r.start_date), _day(r.end_date)) for r in df.itertuples(index=False)}


def _rule(lake, *, rebalance: str = "monthly", min_price: float = 1.0) -> UniverseStore:
    store = UniverseStore(lake)
    store.save(
        UniverseDefinition(
            id="cheap",
            kind="rule",
            spec={"min_price": min_price, "start": "2024-02-01", "rebalance": rebalance},
        )
    )
    return store


def _listed(lake, *tickers: str) -> None:
    lake.upsert_instrument_profile(
        _rows_to_df([TickerProfile(id=t, exchange="NYSE") for t in tickers])
    )


def _late(lake) -> None:
    _listed(lake, "LATE.US")
    seed_daily_bars(lake, "LATE.US", date(2024, 1, 1), date(2024, 4, 30), close=10.0)


def _seed(lake) -> None:
    _listed(lake, "KEEP.US", "CRASH.US")
    seed_daily_bars(lake, "KEEP.US", date(2024, 1, 1), date(2024, 4, 30), close=10.0)
    # CRASH falls under the minimum price in the middle of March
    seed_daily_bars(lake, "CRASH.US", date(2024, 1, 1), date(2024, 3, 8), close=10.0)
    seed_daily_bars(lake, "CRASH.US", date(2024, 3, 11), date(2024, 4, 30), close=0.5)


def test_rebalance_dates_stop_at_the_last_real_rebalance():
    assert rebalance_dates(date(2024, 2, 1), date(2024, 3, 15), "monthly") == [
        date(2024, 2, 1),
        date(2024, 3, 1),
    ]
    assert rebalance_dates(date(2024, 3, 4), date(2024, 3, 14), "weekly") == [
        date(2024, 3, 4),
        date(2024, 3, 11),
    ]


def test_a_daily_refresh_does_not_rerank_between_rebalance_dates(lake):
    _seed(lake)
    _rule(lake)
    refresh_universe(lake, "cheap", as_of=date(2024, 3, 15))
    mid_month = _spans(lake, "cheap")
    # March 15 is no rebalance date: CRASH stays a member until April 1
    assert ("CRASH.US", date(2024, 2, 1), None) in mid_month
    refresh_universe(lake, "cheap", as_of=date(2024, 3, 18))
    assert _spans(lake, "cheap") == mid_month  # the day before is not rewritten
    refresh_universe(lake, "cheap", as_of=date(2024, 4, 2))
    after = _spans(lake, "cheap")
    assert ("CRASH.US", date(2024, 2, 1), date(2024, 4, 1)) in after
    assert ("KEEP.US", date(2024, 2, 1), None) in after


def test_a_refresh_only_appends_new_rebalance_dates(lake):
    _seed(lake)
    _rule(lake)
    refresh_universe(lake, "cheap", as_of=date(2024, 3, 15))
    # bars for LATE arrive afterwards, back to January (a backfill)
    _late(lake)
    refresh_universe(lake, "cheap", as_of=date(2024, 4, 2))
    spans = _spans(lake, "cheap")
    # February and March stay as they were stored; LATE joins on April 1
    assert ("LATE.US", date(2024, 4, 1), None) in spans
    assert not any(t == "LATE.US" and start < date(2024, 4, 1) for t, start, _ in spans)
    assert ("KEEP.US", date(2024, 2, 1), None) in spans


def test_a_changed_definition_is_evaluated_again_from_its_start(lake):
    _seed(lake)
    store = _rule(lake)
    refresh_universe(lake, "cheap", as_of=date(2024, 3, 15))
    _late(lake)
    current = store.get("cheap")
    store.save(current.model_copy(update={"spec": {**current.spec, "min_price": 2.0}}))
    refresh_universe(lake, "cheap", as_of=date(2024, 4, 2))
    assert ("LATE.US", date(2024, 2, 1), None) in _spans(lake, "cheap")


def test_an_empty_rule_universe_is_evaluated_again_once_its_data_arrives(lake):
    _rule(lake)
    # refreshed before any candidate had bars: there is no past to keep
    assert refresh_universe(lake, "cheap", as_of=date(2024, 3, 15)).member_count == 0
    _seed(lake)
    refresh_universe(lake, "cheap", as_of=date(2024, 3, 18))
    assert ("KEEP.US", date(2024, 2, 1), None) in _spans(lake, "cheap")


def test_a_new_name_keeps_the_members_already_picked(lake):
    _seed(lake)
    store = _rule(lake)
    refresh_universe(lake, "cheap", as_of=date(2024, 3, 15))
    _late(lake)
    store.save(store.get("cheap").model_copy(update={"name": "Cheap names"}))
    refresh_universe(lake, "cheap", as_of=date(2024, 4, 2))
    spans = _spans(lake, "cheap")
    assert ("LATE.US", date(2024, 4, 1), None) in spans
    assert not any(t == "LATE.US" and start < date(2024, 4, 1) for t, start, _ in spans)
