"""One statement from two sources, each value from one (REQ-LEAD-HIST-12).

The SEC's figures as filed are read first. The vendor's statements fill
only the line items and periods the SEC data lacks, a value is never a
blend, and each value names its source, filing and grade."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake
from stonks.store.statement_sources import overlay_sec_figures, sec_figures

_N = iter(range(10_000))


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    yield db
    db.close()


def _vendor(lake, ticker="A.US", **values):
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "period_end": date(2022, 12, 31),
                    "frequency": "A",
                    "filing_date": date(2023, 2, 20),
                    **values,
                }
            ]
        ),
        known_at=datetime(2026, 12, 1),  # loaded later: may hold corrections
    )


def _fact(
    lake,
    *,
    ticker="A.US",
    item="revenue",
    concept="us-gaap:Revenues",
    value=100.0,
    start=date(2022, 1, 1),
    end=date(2022, 12, 31),
    filed=date(2023, 2, 20),
    known=datetime(2023, 2, 20, 16),
    accession="0000000001-23-000001",
    form="10-K",
    unit="USD",
):
    n = next(_N)
    lake.con.execute(
        "INSERT INTO filed_fact_versions (ticker, issuer_cik, line_item, concept, unit,"
        " period_start, period_end, form, accession_number, filing_date, known_at,"
        " known_at_basis, value, source, natural_key)"
        " VALUES (?, '0000000001', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'acceptance', ?, 'edgar', ?)",
        [ticker, item, concept, unit, start, end, form, accession, filed, known, value, f"k{n}"],
    )


def test_the_sec_figure_replaces_the_vendor_value_and_the_vendor_fills_the_rest(lake):
    _vendor(lake, revenue=95.0, net_income=10.0)
    _fact(lake, value=100.0)
    pit = PointInTimeLake(lake, datetime(2024, 1, 2))
    row = pit.get_income_statement("A.US").iloc[0]
    assert row["revenue"] == 100.0  # as filed, not the vendor's later figure
    assert row["net_income"] == 10.0  # the SEC data lacks it: the vendor fills it
    sources = pit.statement_sources("income_statement", "A.US").set_index("line_item")
    assert sources.loc["revenue", "source"] == "sec"
    assert sources.loc["revenue", "accession_number"] == "0000000001-23-000001"
    assert sources.loc["revenue", "grade"] == "as_filed"
    assert sources.loc["net_income", "source"] == "vendor"
    assert sources.loc["net_income", "grade"] == "loaded_later"
    assert pd.isna(sources.loc["net_income", "accession_number"])


def test_a_correction_filed_later_is_not_seen_before(lake):
    _vendor(lake, revenue=95.0)
    _fact(lake, value=100.0)
    _fact(
        lake,
        value=90.0,
        filed=date(2024, 2, 20),
        known=datetime(2024, 2, 20, 16),
        accession="0000000001-24-000001",
    )
    before = PointInTimeLake(lake, datetime(2024, 1, 2)).get_income_statement("A.US")
    after = PointInTimeLake(lake, datetime(2024, 3, 1)).get_income_statement("A.US")
    assert before.iloc[0]["revenue"] == 100.0
    assert after.iloc[0]["revenue"] == 90.0


def test_a_period_only_the_sec_has_is_added(lake):
    _vendor(lake, revenue=95.0)
    _fact(
        lake,
        value=50.0,
        start=date(2023, 1, 1),
        end=date(2023, 12, 31),
        filed=date(2024, 2, 20),
        known=datetime(2024, 2, 20, 16),
    )
    frame = PointInTimeLake(lake, datetime(2024, 3, 1)).get_income_statement("A.US")
    assert list(frame["revenue"]) == [50.0, 95.0]  # newest period first
    assert frame.iloc[0]["filing_date"] == pd.Timestamp(2024, 2, 20)


def test_a_quarter_never_fills_a_year(lake):
    _vendor(lake, revenue=95.0)
    _fact(lake, value=25.0, start=date(2022, 10, 1))  # a quarter ending on the same day
    row = PointInTimeLake(lake, datetime(2024, 1, 2)).get_income_statement("A.US").iloc[0]
    assert row["frequency"] == "A" and row["revenue"] == 95.0


def test_the_most_common_element_wins_and_outflows_take_the_cash_flow_sign():
    facts = pd.DataFrame(
        [
            {
                "ticker": "A.US",
                "issuer_cik": "1",
                "line_item": "revenue",
                "concept": c,
                "unit": "USD",
                "period_start": date(2022, 1, 1),
                "period_end": date(2022, 12, 31),
                "form": "10-K",
                "accession_number": "a",
                "filing_date": date(2023, 2, 20),
                "known_at": datetime(2023, 2, 20),
                "value": v,
            }
            for c, v in (
                ("us-gaap:SalesRevenueNet", 1.0),
                ("us-gaap:Revenues", 2.0),
            )
        ]
    )
    found = sec_figures(facts, "income_statement", ["revenue"])
    assert list(found["value"]) == [2.0]
    capex = facts.assign(
        line_item="capital_expenditures",
        concept="us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",
    )
    # The SEC reports a payment as a positive figure. The lake stores cash
    # flows signed (an outflow negative, as the vendor stores capital
    # expenditures), so the SEC figure is read with the sign of a cash flow.
    paid = sec_figures(capex, "cash_flow_statement", ["capital_expenditures"])
    assert list(paid["value"]) == [-2.0]
    dividends = facts.iloc[[1]].assign(
        line_item="dividends_paid", concept="us-gaap:PaymentsOfDividends"
    )
    found = sec_figures(dividends, "cash_flow_statement", ["dividends_paid"])
    assert list(found["value"]) == [-2.0]


def test_a_balance_reads_the_instant(lake):
    lake.upsert_balance_sheet(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2022, 12, 31),
                    "frequency": "A",
                    "filing_date": date(2023, 2, 20),
                    "total_assets": 7.0,
                }
            ]
        ),
        known_at=datetime(2026, 12, 1),
    )
    _fact(lake, item="total_assets", concept="us-gaap:Assets", value=8.0, start=None)
    row = PointInTimeLake(lake, datetime(2024, 1, 2)).get_balance_sheet("A.US").iloc[0]
    assert row["total_assets"] == 8.0


def test_non_us_names_and_empty_facts_read_the_vendor_only(lake):
    _vendor(lake, ticker="SAP.XETRA", revenue=95.0)
    _fact(lake, ticker="SAP.XETRA", value=100.0)
    row = PointInTimeLake(lake, datetime(2024, 1, 2)).get_income_statement("SAP.XETRA").iloc[0]
    assert row["revenue"] == 95.0


def test_every_value_comes_whole_from_one_source():
    vendor = pd.DataFrame(
        [
            {
                "ticker": "A.US",
                "period_end": date(2022, 12, 31),
                "frequency": "A",
                "filing_date": date(2023, 2, 20),
                "revenue": 95.0,
                "net_income": 10.0,
            }
        ]
    )
    figures = pd.DataFrame(
        [
            {
                "period_end": date(2022, 12, 31),
                "frequency": "A",
                "line_item": "revenue",
                "value": 100.0,
                "accession_number": "a",
                "filing_date": date(2023, 2, 20),
            }
        ]
    )
    merged, sources = overlay_sec_figures(vendor, figures, ticker="A.US")
    assert sources is not None
    assert sorted(sources["line_item"]) == ["net_income", "revenue"]  # one source a value
    assert merged.iloc[0]["revenue"] == 100.0


def test_the_statement_history_reads_the_sec_figures_too(lake):
    """The fundamentals reader (QualityValue, QuantValue) reads the history."""
    _vendor(lake, revenue=95.0)
    _fact(lake, value=100.0)
    _fact(
        lake,
        value=50.0,
        start=date(2023, 1, 1),
        end=date(2023, 12, 31),
        filed=date(2024, 2, 20),
        known=datetime(2024, 2, 20, 16),
    )
    pit = PointInTimeLake(lake, datetime(2024, 3, 1))
    history = pit.get_statement_history("income_statement", "A.US")
    assert list(history["revenue"]) == [100.0, 50.0]  # oldest period first
    assert history.iloc[1]["available_date"] == date(2024, 2, 21)
    # before the 2023 report was filed, only the year before is there
    early = PointInTimeLake(lake, datetime(2024, 1, 2)).get_statement_history(
        "income_statement", "A.US"
    )
    assert list(early["revenue"]) == [100.0]


def test_statements_as_of_reads_the_sec_figures_too(lake):
    """The single-day statement read (``get_statements_as_of``) overlays the
    SEC's figures as filed like the other reads, newest period first."""
    _vendor(lake, revenue=95.0, net_income=10.0)
    _fact(lake, value=100.0)
    _fact(
        lake,
        value=50.0,
        start=date(2023, 1, 1),
        end=date(2023, 12, 31),
        filed=date(2024, 2, 20),
        known=datetime(2024, 2, 20, 16),
    )
    pit = PointInTimeLake(lake, datetime(2024, 3, 1))
    rows = pit.get_statements_as_of("income_statement", "A.US", None)
    assert list(rows["revenue"]) == [50.0, 100.0]  # newest period first
    assert rows.iloc[1]["net_income"] == 10.0  # the vendor fills the rest
    assert rows.iloc[0]["available_date"] == date(2024, 2, 21)
    # an earlier day than the decision sees only what was filed by then
    early = pit.get_statements_as_of("income_statement", "A.US", date(2024, 1, 2))
    assert list(early["revenue"]) == [100.0]
    # a frequency narrows the SEC rows too
    assert pit.get_statements_as_of("income_statement", "A.US", None, frequency="Q").empty


def test_statements_as_of_drops_flagged_sec_periods(lake):
    _vendor(lake, revenue=95.0)
    _fact(lake, value=100.0)
    lake.con.execute(
        "INSERT INTO statement_flags (ticker, period_end, frequency, check_id, severity,"
        " detail, flagged_at) VALUES ('A.US', DATE '2022-12-31', 'A', 'test', 'error', 'bad',"
        " TIMESTAMP '2024-01-01')"
    )
    pit = PointInTimeLake(lake, datetime(2024, 3, 1))
    rows = pit.get_statements_as_of("income_statement", "A.US", None, exclude_flagged=True)
    assert rows.empty
