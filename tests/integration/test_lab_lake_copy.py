"""copy_universe_lake: an in-memory lake holding every non-bar table a
strategy may read, filtered to the universe."""

from __future__ import annotations

import pickle
from datetime import date

import duckdb
import pytest

from stonks.lab.lake_copy import copy_universe_lake, unread_tables
from stonks.lab.parallel import PortableLake
from stonks.store.lake import DuckDBLake
from stonks.strategies.base import BaseStrategy
from stonks.strategies.examples.momentum import Momentum
from stonks.strategies.examples.tvl_deviation import TVLDeviationStrategy
from stonks.strategies.macro_regime import MacroRegimeFilter
from stonks.strategies.regime import RegimeFilter


@pytest.fixture
def rich_lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    con = lake.con
    for t in ("IN.US", "OUT.US"):
        con.execute(
            "INSERT INTO instruments (id, asset_class, sector) VALUES (?, 'equity', 'Tech')", [t]
        )
        con.execute(
            "INSERT INTO income_statement (ticker, period_end, frequency, filing_date, revenue)"
            " VALUES (?, DATE '2025-12-31', 'Q', DATE '2026-02-01', 123.0)",
            [t],
        )
        con.execute(
            "INSERT INTO balance_sheet (ticker, period_end, frequency, total_assets)"
            " VALUES (?, DATE '2025-12-31', 'Q', 9.0)",
            [t],
        )
        con.execute(
            "INSERT INTO dividends (ticker, ex_date, amount) VALUES (?, DATE '2026-01-15', 0.5)",
            [t],
        )
        con.execute(
            "INSERT INTO bars (ticker, timestamp, interval, open, high, low, close, adj_close,"
            " volume) VALUES (?, TIMESTAMP '2026-01-02', '1d', 1, 1, 1, 1, 1, 1)",
            [t],
        )
    con.execute(
        "INSERT INTO macro_indicators (country_iso, indicator, observation_date, value)"
        " VALUES ('USA', 'real_gdp_total', DATE '2025-01-01', 1.5)"
    )
    con.execute(
        "INSERT INTO ingest_runs (id, source, kind, started_at, status)"
        " VALUES (1, 'x', 'prices', TIMESTAMP '2026-01-01', 'ok')"
    )
    yield lake
    lake.close()


def test_copies_universe_rows_of_every_ticker_keyed_table(rich_lake):
    with copy_universe_lake(rich_lake, ["IN.US"]) as copy:
        assert copy.sql("SELECT id FROM instruments")["id"].tolist() == ["IN.US"]
        assert copy.sql("SELECT sector FROM instruments")["sector"].tolist() == ["Tech"]
        stmt = copy.get_income_statement("IN.US")
        assert stmt["revenue"].tolist() == [123.0]
        assert str(stmt["filing_date"].iloc[0])[:10] == str(date(2026, 2, 1))
        assert copy.get_income_statement("OUT.US").empty
        assert copy.count_rows("balance_sheet") == 1
        assert copy.get_dividends("IN.US")["amount"].tolist() == [0.5]
        assert copy.count_rows("dividends") == 1


def test_copies_tables_without_a_ticker_column_whole(rich_lake):
    with copy_universe_lake(rich_lake, ["IN.US"]) as copy:
        assert copy.sql("SELECT value FROM macro_indicators")["value"].tolist() == [1.5]


def test_skips_bars_and_operational_tables(rich_lake):
    with copy_universe_lake(rich_lake, ["IN.US"]) as copy:
        assert copy.count_rows("bars") == 0
        assert copy.count_rows("ingest_runs") == 0


def test_is_a_separate_in_memory_lake_and_source_stays_usable(rich_lake):
    with copy_universe_lake(rich_lake, ["IN.US"]) as copy:
        copy.con.execute("DELETE FROM dividends")
    assert rich_lake.count_rows("dividends") == 2
    assert rich_lake.count_rows("bars") == 2


def test_fund_and_option_rows_are_filtered_to_the_universe(rich_lake):
    for t in ("IN.US", "OUT.US"):
        rich_lake.con.execute(
            "INSERT INTO fund_holdings (fund, holding, as_of, source, weight, known_at)"
            " VALUES (?, 'A.US', DATE '2026-01-02', 'x', 1.0, TIMESTAMP '2026-01-02')",
            [t],
        )
        rich_lake.con.execute(
            "INSERT INTO option_quotes (contract_id, as_of, source, underlying)"
            " VALUES (? || '-C', DATE '2026-01-02', 'x', ?)",
            [t, t],
        )
    with copy_universe_lake(rich_lake, ["IN.US"]) as copy:
        assert copy.sql("SELECT fund FROM fund_holdings")["fund"].tolist() == ["IN.US"]
        assert copy.sql("SELECT underlying AS u FROM option_quotes")["u"].tolist() == ["IN.US"]


class _ByAUser(BaseStrategy):
    """Reads macro data and does not say so."""

    id = "undeclared_fake"


def test_market_tables_are_left_out_only_when_stonks_knows_they_are_not_read():
    left = unread_tables(Momentum({}))
    assert {"macro_indicators", "macro_indicators_versions", "defi_tvl"} <= left
    assert "defi_tvl" not in unread_tables(TVLDeviationStrategy)
    macro = unread_tables(MacroRegimeFilter)
    assert not {"macro_indicators", "macro_indicators_versions"} & macro
    assert "defi_tvl" in macro
    assert unread_tables(_ByAUser({})) == frozenset()
    # a wrapper around a strategy that is not ours
    path = f"{_ByAUser.__module__}:{_ByAUser.__name__}"
    assert unread_tables(MacroRegimeFilter, {"inner_class_path": path}) == frozenset()


def test_the_regime_filter_says_which_tables_its_signs_read():
    price = {"conditions": [{"kind": "price_trend", "ticker": "SPY.US"}]}
    vix = {"conditions": [{"kind": "vix_term_structure"}]}
    assert RegimeFilter.data_tables_for(price) == ()
    assert RegimeFilter.data_tables_for(vix) == ("macro_indicators",)


def test_reading_a_table_that_was_left_out_fails_instead_of_looking_empty(rich_lake):
    handle = PortableLake(rich_lake, ["IN.US"], leave_out=["macro_indicators"])
    there = pickle.loads(pickle.dumps(handle))
    try:
        for lake in (there.lake, there.scratch()._lake):
            with pytest.raises(duckdb.CatalogException):
                lake.sql("SELECT * FROM macro_indicators")
    finally:
        there.close()
    assert "macro_indicators" not in handle.__getstate__()["frames"]
