"""A profile from a source that knows less never undoes what a better one
stored: the listing venue and the delisted and bank flags."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pandas as pd

from stonks.app.charts import ChartService
from stonks.execution.brokers.ibkr.contracts import lake_instrument_lookup
from stonks.ingest.schemas import TickerProfile
from stonks.store.lake import DuckDBLake


def _store(lake, **values) -> None:
    profile = TickerProfile(id="AAPL.US", **values)
    lake.upsert_instrument_profile(pd.DataFrame([profile.model_dump()]))


def _row(lake) -> tuple:
    return lake.con.execute(
        "SELECT exchange, is_delisted, is_bank FROM instruments WHERE id = 'AAPL.US'"
    ).fetchone()


def test_a_poorer_profile_keeps_the_venue_and_the_flags(lake):
    _store(lake, exchange="NASDAQ", is_delisted=True, is_bank=True)
    _store(lake, exchange="US", name="Apple Inc")  # what Yahoo knows
    assert _row(lake) == ("NASDAQ", True, True)
    found = lake_instrument_lookup(lake)("AAPL.US")
    assert found is not None and found.exchange == "NASDAQ"


def test_the_suffix_fills_a_gap_and_a_real_venue_replaces_it(lake):
    _store(lake, exchange="US")
    assert _row(lake) == ("US", None, None)
    _store(lake, exchange="NYSE", is_delisted=False)
    _store(lake, exchange="NASDAQ")  # it moved its listing
    assert _row(lake) == ("NASDAQ", False, None)


def test_a_chart_opens_for_a_company_whose_flags_nobody_knows(lake):
    """Its facts are read while the flag is empty, not only true or false."""
    _store(lake, exchange="US", name="Apple Inc")

    class _Context:
        @contextmanager
        def lake(self) -> Iterator[DuckDBLake]:
            yield lake

    facts = ChartService(_Context())._facts("AAPL.US")  # type: ignore[arg-type]
    assert (facts["name"], facts["is_delisted"], facts["delisted_on"]) == ("Apple Inc", False, None)
