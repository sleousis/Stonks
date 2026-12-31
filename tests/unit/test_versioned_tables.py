"""Every table that keeps versions follows one rule for a stamp seen before,
a stamp from the past and a row that did not change (store/versions.py), and
no upsert lets a missing field erase a stored value."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

import pandas as pd
import pytest

from stonks.calendars.store import CalendarStore
from stonks.ingest.calendar_schemas import DividendEventRow, EarningsEventRow
from stonks.ingest.reference_schemas import (
    ExchangeDetailsRow,
    IpoEventRow,
    SplitEventRow,
    TreasuryRateRow,
)
from stonks.store.lake import DuckDBLake
from stonks.store.reference import ReferenceStore

DAY = date(2024, 1, 2)
#: After every filing date used here, so no first version is older.
T0, T1, T2, T3 = (datetime(2026, 10, d, 12) for d in (1, 2, 3, 4))

Write = Callable[[DuckDBLake, Any, Any, datetime], object]


@dataclass(frozen=True)
class Table:
    """``write`` stores one row whose two watched ``columns`` hold the given
    values, stamped with a time."""

    name: str
    columns: tuple[str, str]
    write: Write
    old: tuple[Any, Any] = (1.0, 2.0)
    new: tuple[Any, Any] = (3.0, 4.0)
    versions: str = ""
    #: A NULL is an answer here, or a row cannot be written without a value.
    keeps_on_null: bool = True

    @property
    def twin(self) -> str:
        return self.versions or f"{self.name}_versions"

    def now(self, lake: DuckDBLake) -> tuple[Any, ...] | None:
        return lake.con.execute(f"SELECT {', '.join(self.columns)} FROM {self.name}").fetchone()

    def said(self, lake: DuckDBLake) -> list[tuple[Any, ...]]:
        return lake.con.execute(
            f"SELECT known_at, {', '.join(self.columns)} FROM {self.twin} ORDER BY known_at"
        ).fetchall()


def _statement(method: str, first: str, second: str) -> Write:
    def write(lake: DuckDBLake, a: Any, b: Any, at: datetime) -> object:
        row = {
            "ticker": "A.US",
            "period_end": DAY,
            "frequency": "quarterly",
            "filing_date": date(2024, 2, 1),
            first: a,
            second: b,
        }
        return getattr(lake, method)(pd.DataFrame([row]), known_at=at)

    return write


def _frame(method: str, key: dict[str, Any], first: str, second: str) -> Write:
    def write(lake: DuckDBLake, a: Any, b: Any, at: datetime) -> object:
        return getattr(lake, method)(pd.DataFrame([{**key, first: a, second: b}]), known_at=at)

    return write


def _rows(store: type, method: str, row: Callable[[Any, Any], Any]) -> Write:
    def write(lake: DuckDBLake, a: Any, b: Any, at: datetime) -> object:
        return getattr(store(lake), method)([row(a, b)], source="fake", known_at=at)

    return write


VERSIONED = [
    Table(
        "income_statement",
        ("revenue", "net_income"),
        _statement("upsert_income_statement", "revenue", "net_income"),
    ),
    Table(
        "balance_sheet",
        ("total_assets", "cash"),
        _statement("upsert_balance_sheet", "total_assets", "cash"),
    ),
    Table(
        "cash_flow_statement",
        ("free_cash_flow", "net_income"),
        _statement("upsert_cash_flow_statement", "free_cash_flow", "net_income"),
    ),
    Table(
        "instruments",
        ("sector", "gic_sector"),
        _frame(
            "upsert_instrument_profile",
            {"id": "A.US", "asset_class": "equity"},
            "sector",
            "gic_sector",
        ),
        old=("Technology", "Software"),
        new=("Energy", "Oil"),
        versions="instrument_sector_versions",
    ),
    Table(
        "macro_indicators",
        ("value", "country_name"),
        _frame(
            "upsert_macro_indicators",
            {"country_iso": "USA", "indicator": "x", "observation_date": DAY, "period": "Annual"},
            "value",
            "country_name",
        ),
        old=(1.0, "USA"),
        new=(3.0, "United States"),
        keeps_on_null=False,
    ),
    Table(
        "fx_rates",
        ("rate", "source"),
        _frame(
            "upsert_fx_rates",
            {"base_currency": "EUR", "quote_currency": "USD", "observation_date": DAY},
            "rate",
            "source",
        ),
        old=(1.1, "a"),
        new=(1.2, "b"),
    ),
    Table(
        "analyst_forecasts",
        ("growth", "eps_estimate_avg"),
        _frame(
            "upsert_analyst_forecasts",
            {"ticker": "A.US", "period_end": DAY, "period_relative": "current_quarter"},
            "growth",
            "eps_estimate_avg",
        ),
    ),
    Table(
        "exchange_details",
        ("open_local", "close_local"),
        _rows(
            ReferenceStore,
            "upsert_exchange_details",
            lambda a, b: ExchangeDetailsRow(exchange="LSE", open_local=a, close_local=b),
        ),
        old=(time(8), time(16)),
        new=(time(9), time(17)),
    ),
    Table(
        "treasury_rates",
        ("rate", "cusip"),
        _rows(
            ReferenceStore,
            "upsert_treasury_rates",
            lambda a, b: TreasuryRateRow(
                curve="par_nominal", tenor="10Y", observation_date=DAY, rate=a, cusip=b
            ),
        ),
        old=(4.0, "x"),
        new=(4.1, "y"),
    ),
    Table(
        "ipo_calendar",
        ("price_low", "price_high"),
        _rows(
            ReferenceStore,
            "upsert_ipos",
            lambda a, b: IpoEventRow(ticker="A.US", filing_date=DAY, price_low=a, price_high=b),
        ),
    ),
    Table(
        "split_calendar",
        ("old_shares", "new_shares"),
        _rows(
            ReferenceStore,
            "upsert_splits",
            lambda a, b: SplitEventRow(ticker="A.US", split_date=DAY, old_shares=a, new_shares=b),
        ),
    ),
    Table(
        "earnings_calendar",
        ("eps_estimate", "eps_actual"),
        _rows(
            CalendarStore,
            "upsert_earnings",
            lambda a, b: EarningsEventRow(
                ticker="A.US", period_end=DAY, report_date=DAY, eps_estimate=a, eps_actual=b
            ),
        ),
        keeps_on_null=False,
    ),
    Table(
        "dividend_calendar",
        ("amount", "pay_date"),
        _rows(
            CalendarStore,
            "upsert_dividends",
            lambda a, b: DividendEventRow(ticker="A.US", ex_date=DAY, amount=a, pay_date=b),
        ),
        old=(1.0, date(2024, 2, 1)),
        new=(3.0, date(2024, 2, 2)),
    ),
]

every_table = pytest.mark.parametrize("table", VERSIONED, ids=lambda t: t.name)


def test_every_table_with_versions_is_covered(lake):
    twins = {
        str(name)
        for (name,) in lake.con.execute(
            "SELECT table_name FROM information_schema.columns WHERE column_name = 'known_at'"
            " AND (table_name LIKE '%\\_versions' ESCAPE '\\')"
        ).fetchall()
    }
    # A fund's holdings are versioned as whole lists. The figures of a filing
    # are keyed by that filing, so they never change.
    others = {"fund_holdings_versions", "filed_fact_versions", "european_fact_versions"}
    assert twins - others == {t.twin for t in VERSIONED}


@every_table
def test_a_row_that_did_not_change_adds_no_version(lake, table):
    table.write(lake, *table.old, T1)
    table.write(lake, *table.old, T2)
    assert table.said(lake) == [(T1, *table.old)]


@every_table
def test_a_second_write_with_the_same_stamp_replaces_the_version(lake, table):
    table.write(lake, *table.old, T1)
    table.write(lake, *table.new, T1)
    assert table.now(lake) == table.new
    assert table.said(lake) == [(T1, *table.new)]


@every_table
def test_an_older_stamp_lands_in_its_place_and_the_table_stays_the_latest_view(lake, table):
    table.write(lake, *table.new, T2)
    table.write(lake, *table.old, T1)
    assert table.now(lake) == table.new
    assert table.said(lake) == [(T1, *table.old), (T2, *table.new)]
    # again, and once more in between with what was known then: nothing new
    table.write(lake, *table.old, T1)
    table.write(lake, *table.old, datetime(2026, 10, 2, 18))
    assert table.said(lake) == [(T1, *table.old), (T2, *table.new)]


@pytest.mark.parametrize(
    "table",
    # their second field may be missing, and a rate always has its first
    [t for t in VERSIONED if t.keeps_on_null and t.name != "fx_rates"],
    ids=lambda t: t.name,
)
def test_an_older_version_never_learns_what_was_seen_later(lake, table):
    table.write(lake, table.old[0], None, T0)
    table.write(lake, *table.new, T3)
    table.write(lake, table.new[0], None, T1)
    assert table.said(lake)[1] == (T1, table.new[0], None)
    assert table.now(lake) == table.new


# ---- a missing field -------------------------------------------------------------


@every_table
def test_a_missing_field_keeps_the_stored_value_and_adds_no_version(lake, table):
    if table.name == "fx_rates":
        pytest.skip("a rate is stored whole")
    table.write(lake, *table.old, T1)
    table.write(lake, table.old[0], None, T2)
    if table.keeps_on_null:
        assert table.now(lake) == table.old
        assert table.said(lake) == [(T1, *table.old)]
    else:  # here the vendor's NULL is its answer, and the versions keep the old one
        assert table.now(lake) == (table.old[0], None)
        assert table.said(lake) == [(T1, *table.old), (T2, table.old[0], None)]


@pytest.mark.parametrize(
    ("method", "name", "full", "key"),
    [
        (
            "upsert_crypto_profile",
            "crypto_profiles",
            {"ticker": "BTC-USD.CC", "blockchain": "Bitcoin", "max_supply": 21e6},
            ("ticker",),
        ),
        (
            "upsert_bond_profile",
            "bond_profiles",
            {"ticker": "US10Y.GBOND", "coupon_rate": 4.25, "maturity_date": date(2035, 11, 15)},
            ("ticker",),
        ),
        (
            "upsert_bond_yields",
            "bond_yield_history",
            {"ticker": "US10Y.GBOND", "date": DAY, "yield_to_maturity": 4.1, "clean_price": 99.0},
            ("ticker", "date"),
        ),
        (
            "upsert_commodity_contract",
            "commodity_contracts",
            {"ticker": "GC.COMM", "contract_size": 100.0, "expiry_date": date(2027, 1, 2)},
            ("ticker",),
        ),
        (
            "upsert_earnings_announcements",
            "earnings_announcements",
            {
                "ticker": "A.US",
                "period_end": DAY,
                "report_date": date(2024, 2, 1),
                "eps_estimate": 1.0,
                "eps_actual": 1.1,
            },
            ("ticker", "period_end", "report_date"),
        ),
    ],
    ids=lambda v: v if isinstance(v, str) and not v.startswith("upsert") else "",
)
def test_a_poorer_answer_never_erases_what_is_stored(lake, method, name, full, key):
    cols = [
        row[0]
        for row in lake.con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [name]
        ).fetchall()
    ]
    store = getattr(lake, method)
    store(pd.DataFrame([full]).reindex(columns=cols))
    before = lake.con.execute(f"SELECT {', '.join(full)} FROM {name}").fetchall()
    store(pd.DataFrame([{k: full[k] for k in key}]).reindex(columns=cols))
    assert lake.con.execute(f"SELECT {', '.join(full)} FROM {name}").fetchall() == before


def test_a_real_value_still_overwrites_and_an_open_membership_stays_open(lake):
    span = {"universe_id": "u", "ticker": "A.US", "start_date": DAY}
    lake.upsert_universe_membership(pd.DataFrame([{**span, "end_date": date(2025, 1, 1)}]))
    lake.upsert_universe_membership(pd.DataFrame([{**span, "end_date": None}]))
    row = lake.con.execute("SELECT end_date FROM universe_membership").fetchone()
    assert row == (None,)
