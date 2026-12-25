"""REQ-DATA-GOV-5: every order the tick decides links the data it used, the
session of its bar, the source and ingest run that last wrote that series,
and the price check of the day."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Order
from stonks.production.order_lineage import data_lineage, stamp_lineage
from stonks.production.price_check import PriceCheckItem, PriceCheckReport, record_check
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

AS_OF = date(2026, 3, 20)


@pytest.fixture
def lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    frame = pd.DataFrame(
        {
            "ticker": ["UP.US", "UP.US"],
            "timestamp": pd.to_datetime([date(2026, 3, 19), date(2026, 3, 20)]),
            "open": [1.0, 1.0],
            "high": [1.0, 1.0],
            "low": [1.0, 1.0],
            "close": [1.0, 1.0],
            "adj_close": [1.0, 1.0],
            "volume": [10, 10],
        }
    )
    lake.upsert_bars(frame, Interval.DAY_1, run_id=42, source="eodhd")
    yield lake
    lake.close()


@pytest.fixture
def state(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    yield state
    state.close()


def _order(ticker: str, context: dict | None = None) -> Order:
    return Order(
        ticker=ticker,
        side="buy",
        quantity=1.0,
        client_id=f"c-{ticker}",
        decision_context=context,
    )


def test_lineage_names_the_bar_source_run_and_price_check(lake, state):
    report = PriceCheckReport(
        as_of=AS_OF,
        source="yahoo",
        status="clean",
        items=(PriceCheckItem(ticker="UP.US", status="ok", detail="matches"),),
    )
    check_id = record_check(state, report, checked_at=datetime(2026, 3, 20, 20, tzinfo=UTC))
    lineage = data_lineage(
        lake, state, {"UP.US": date(2026, 3, 20), "NEW.US": date(2026, 3, 18)}, AS_OF
    )
    assert lineage["UP.US"] == {
        "bar_session": "2026-03-20",
        "bar_interval": "1d",
        "source": "eodhd",
        "ingest_run_id": 42,
        "price_check_id": check_id,
        "price_check_status": "ok",
    }
    # a series written before provenance was kept, and not in the check
    assert lineage["NEW.US"] == {
        "bar_session": "2026-03-18",
        "bar_interval": "1d",
        "source": None,
        "ingest_run_id": None,
        "price_check_id": check_id,
        "price_check_status": None,
    }


def test_no_price_check_that_day_links_none(lake, state):
    lineage = data_lineage(lake, state, {"UP.US": date(2026, 3, 20)}, AS_OF)
    assert lineage["UP.US"]["price_check_id"] is None
    assert lineage["UP.US"]["price_check_status"] is None


def test_stamp_keeps_the_context_and_adds_the_data():
    lineage = {"UP.US": {"bar_session": "2026-03-20", "source": "eodhd"}}
    stamped = stamp_lineage([_order("UP.US", {"trigger": "signal"}), _order("GONE.US")], lineage)
    assert stamped[0].decision_context == {
        "trigger": "signal",
        "data": {"bar_session": "2026-03-20", "source": "eodhd"},
    }
    # an order with no priced bar is left as it was
    assert stamped[1].decision_context is None


def test_stamp_never_overwrites_data_an_order_already_names():
    order = _order("UP.US", {"data": {"source": "broker"}})
    [same] = stamp_lineage([order], {"UP.US": {"source": "eodhd"}})
    assert same.decision_context == {"data": {"source": "broker"}}


def test_a_lake_without_provenance_still_links_the_session(tmp_path, state):
    class NoWrites:
        def bar_last_writes(self, tickers):
            raise RuntimeError("busy")

    lineage = data_lineage(NoWrites(), state, {"UP.US": date(2026, 3, 20)}, AS_OF)
    assert lineage["UP.US"]["bar_session"] == "2026-03-20"
    assert lineage["UP.US"]["source"] is None
