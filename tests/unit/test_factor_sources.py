"""Each factor value can name its source, filing and grade (REQ-LEAD-HIST-12).

For one name and decision day, the statement values a factor's tables hold
then, each with where it came from: the SEC filing (accession number) for a
figure as filed, else the vendor, with the evidence grade."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.factors.library.fundamentals import FundamentalFactor
from stonks.factors.registry import resolve_factor
from stonks.factors.sources import STATEMENT_TABLES, statement_tables, value_sources
from stonks.store.lake import DuckDBLake


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    yield db
    db.close()


def _income(lake, period: date, filed: date, **values):
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": period,
                    "frequency": "A",
                    "filing_date": filed,
                    **values,
                }
            ]
        ),
        known_at=datetime(2026, 12, 1),
    )


def _fact(lake, value: float) -> None:
    lake.con.execute(
        "INSERT INTO filed_fact_versions (ticker, issuer_cik, line_item, concept, unit,"
        " period_start, period_end, form, accession_number, filing_date, known_at,"
        " known_at_basis, value, source, natural_key) VALUES ('A.US', '1', 'revenue',"
        " 'us-gaap:Revenues', 'USD', DATE '2022-01-01', DATE '2022-12-31', '10-K',"
        " '0000000001-23-000001', DATE '2023-02-20', TIMESTAMP '2023-02-20 16:00',"
        " 'acceptance', ?, 'edgar', 'k1')",
        [value],
    )


def _factor() -> FundamentalFactor:
    factor = resolve_factor("piotroski_f")
    assert isinstance(factor, FundamentalFactor)
    return factor


def test_only_statement_tables_are_named():
    assert statement_tables(_factor()) == [
        "income_statement",
        "balance_sheet",
        "cash_flow_statement",
    ]
    assert statement_tables(resolve_factor("ROC20")) == []
    assert set(STATEMENT_TABLES) == {"income_statement", "balance_sheet", "cash_flow_statement"}


def test_each_value_names_its_source_filing_and_grade(lake):
    _income(lake, date(2022, 12, 31), date(2023, 2, 20), revenue=95.0, net_income=10.0)
    _fact(lake, 100.0)
    got = value_sources(lake, _factor(), "A.US", date(2024, 1, 2))
    rows = got.set_index("line_item")
    assert rows.loc["revenue", "source"] == "sec"
    assert rows.loc["revenue", "accession_number"] == "0000000001-23-000001"
    assert rows.loc["revenue", "grade"] == "as_filed"
    assert rows.loc["net_income", "source"] == "vendor"
    assert rows.loc["net_income", "grade"] == "loaded_later"
    assert set(got["statement"]) == {"income_statement"}


def test_only_the_newest_periods_known_then_are_listed(lake):
    for year in (2019, 2020, 2021, 2022):
        _income(lake, date(year, 12, 31), date(year + 1, 2, 20), revenue=float(year))
    got = value_sources(lake, _factor(), "A.US", date(2023, 1, 2), periods=2)
    # the 2022 report was not filed yet on that day
    assert sorted(set(got["period_end"])) == [date(2020, 12, 31), date(2021, 12, 31)]


def test_a_factor_on_prices_names_no_sources(lake):
    got = value_sources(lake, resolve_factor("ROC20"), "A.US", date(2024, 1, 2))
    assert got.empty
