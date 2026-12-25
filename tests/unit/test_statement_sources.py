"""One statement from two sources, each value from one (REQ-LEAD-HIST-12).

The SEC's figures as filed are read first. The vendor's statements fill
only the line items and periods the SEC data lacks, a value is never a
blend, and each value names its source, filing and grade."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.store.lake import STATEMENT_COLUMNS, DuckDBLake
from stonks.store.pit import PointInTimeLake
from stonks.store.statement_sources import (
    overlay_sec_figures,
    sec_figures,
    sec_figures_sql,
    sec_line_items,
)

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


def test_a_share_count_is_read_as_first_filed_so_a_split_counts_once(lake):
    """The report after a 4 for 1 split restates last year's count in new
    shares. Read that way, the split would count twice and look like the
    company had bought back three quarters of its shares."""
    from stonks.factors.statements import net_share_issuance

    shares = {
        "item": "common_stock_shares_outstanding",
        "concept": "us-gaap:CommonStockSharesOutstanding",
        "unit": "shares",
        "start": None,
    }
    old, new = date(2021, 12, 31), date(2022, 12, 31)
    filed = {"filed": date(2022, 2, 20), "known": datetime(2022, 2, 20, 16)}
    _fact(lake, **shares, end=old, value=100.0, accession="0000000001-22-000001", **filed)
    _fact(lake, **shares, end=old, value=400.0)  # restated by the next report
    _fact(lake, **shares, end=new, value=400.0)
    lake.con.execute(
        "INSERT INTO stock_splits (ticker, date, ratio) VALUES ('A.US', DATE '2022-06-01', 4.0)"
    )
    pit = PointInTimeLake(lake, datetime(2023, 6, 1))
    rows = pit.get_balance_sheet("A.US")
    annual = rows[rows["frequency"] == "A"].set_index("period_end")
    counts = annual["common_stock_shares_outstanding"]
    assert [float(counts.loc[d]) for d in (pd.Timestamp(old), pd.Timestamp(new))] == [100.0, 400.0]
    assert net_share_issuance(pit, "A.US", datetime(2023, 6, 1)) == pytest.approx(0.0)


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
                "ticker": "A.US",
                "period_end": date(2022, 12, 31),
                "frequency": "A",
                "line_item": "revenue",
                "value": 100.0,
                "accession_number": "a",
                "filing_date": date(2023, 2, 20),
            }
        ]
    )
    merged, sources = overlay_sec_figures(vendor, figures)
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


def test_a_52_week_year_end_is_the_vendors_month_end_not_a_second_period(lake):
    """A vendor may stamp the month end (30 September) where the company's
    year ended on 24 September. That is one period, or a trailing sum would
    count it twice and a growth rate would compare a year with itself."""
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2022, 9, 30),
                    "frequency": "A",
                    "filing_date": date(2022, 10, 28),
                    "revenue": 95.0,
                    "net_income": 9.0,
                }
            ]
        ),
        known_at=datetime(2026, 12, 1),
    )
    _fact(
        lake,
        value=100.0,
        start=date(2021, 9, 26),
        end=date(2022, 9, 24),
        filed=date(2022, 10, 28),
        known=datetime(2022, 10, 28, 6),
    )
    pit = PointInTimeLake(lake, datetime(2023, 1, 3))
    for rows in (
        pit.get_income_statement("A.US"),
        pit.get_statement_history("income_statement", "A.US"),
        pit.get_statements_as_of("income_statement", "A.US", None),
    ):
        assert [pd.Timestamp(p) for p in rows["period_end"]] == [pd.Timestamp(2022, 9, 30)]
        assert rows.iloc[0]["revenue"] == 100.0
        assert rows.iloc[0]["net_income"] == 9.0
    sources = pit.statement_sources("income_statement", "A.US").set_index("line_item")
    assert sources.loc["revenue", "source"] == "sec"
    assert set(sources["period_end"]) == {date(2022, 9, 30)}


def test_sec_only_periods_a_few_days_apart_are_one_period(lake):
    """Two figures of one filing tagged a day apart are the same period."""
    _fact(lake, value=100.0, end=date(2022, 12, 31))
    _fact(
        lake, item="net_income", concept="us-gaap:NetIncomeLoss", value=7.0, end=date(2022, 12, 30)
    )
    rows = PointInTimeLake(lake, datetime(2024, 1, 2)).get_income_statement("A.US")
    assert len(rows) == 1
    assert rows.iloc[0]["revenue"] == 100.0 and rows.iloc[0]["net_income"] == 7.0
    assert rows.iloc[0]["currency"] == "USD"


def test_a_company_that_reports_in_another_currency_keeps_the_vendors_values(lake):
    """A foreign company's dollar figures are a convenience translation. In
    a row of yuan they would be wrong by the exchange rate."""
    _vendor(lake, currency="CNY", revenue=700.0, net_income=70.0)
    _fact(lake, value=100.0)
    _fact(lake, value=50.0, start=date(2021, 1, 1), end=date(2021, 12, 31))
    rows = PointInTimeLake(lake, datetime(2024, 1, 2)).get_income_statement("A.US")
    assert list(rows["revenue"]) == [700.0]


def test_a_flagged_period_stays_out_when_the_sec_stamps_another_day(lake):
    _vendor(lake, revenue=95.0)
    _fact(lake, value=100.0, end=date(2022, 12, 28))
    lake.con.execute(
        "INSERT INTO statement_flags (ticker, period_end, frequency, check_id, severity,"
        " detail, flagged_at) VALUES ('A.US', DATE '2022-12-31', 'A', 'test', 'error', 'bad',"
        " TIMESTAMP '2024-01-01')"
    )
    pit = PointInTimeLake(lake, datetime(2024, 3, 1))
    rows = pit.get_statements_as_of("income_statement", "A.US", None, exclude_flagged=True)
    assert rows.empty


def test_the_sql_and_the_frame_pick_the_same_figures(lake):
    """The set-based readers (screens, the evidence report) use
    :func:`sec_figures_sql`, a decision uses :func:`sec_figures`. One rule."""
    _fact(lake, value=1.0, concept="us-gaap:SalesRevenueNet")
    _fact(lake, value=2.0)
    _fact(lake, value=3.0, start=date(2022, 10, 1))  # a quarter
    _fact(lake, value=4.0, start=date(2022, 7, 1))  # half a year: neither
    _fact(lake, value=5.0, unit="CNY")
    _fact(lake, value=6.0, end=date(2021, 12, 31), start=date(2021, 1, 1))
    _fact(
        lake,
        value=7.0,
        end=date(2021, 12, 31),
        start=date(2021, 1, 1),
        known=datetime(2024, 2, 20),
        filed=date(2024, 2, 20),
        accession="0000000001-24-000001",
    )
    _fact(lake, ticker="B.US", item="total_assets", concept="us-gaap:Assets", value=8.0, start=None)
    _fact(
        lake,
        ticker="B.US",
        item="total_assets",
        concept="us-gaap:Assets",
        value=8.5,
        start=None,
        end=date(2022, 6, 30),
        form="10-Q",
    )
    _fact(lake, value=8.7, start=date(2021, 7, 1), end=date(2022, 6, 30), form="10-Q")
    _fact(
        lake,
        item="capital_expenditures",
        concept="us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",
        value=9.0,
    )
    for year, value in ((23, 10.0), (24, 40.0)):  # a count restated after a split
        _fact(
            lake,
            item="common_stock_shares_outstanding",
            concept="us-gaap:CommonStockSharesOutstanding",
            unit="shares",
            value=value,
            start=None,
            filed=date(2000 + year, 2, 20),
            known=datetime(2000 + year, 2, 20, 16),
            accession=f"0000000001-{year}-000001",
        )
    tickers = ["A.US", "B.US"]
    facts = lake.get_filed_facts(tickers)
    columns = [
        "revenue",
        "total_assets",
        "capital_expenditures",
        "common_stock_shares_outstanding",
    ]
    for table in ("income_statement", "balance_sheet", "cash_flow_statement"):
        frame = sec_figures(facts, table, columns)
        found = lake.con.execute(sec_figures_sql(table, columns), {"tickers": tickers}).df()
        key = ["ticker", "period_end", "frequency", "line_item"]

        def shown(df):
            out = [
                (r.ticker, pd.Timestamp(r.period_end), r.frequency, r.line_item, r.value)
                for r in df.itertuples(index=False)
            ]
            return sorted(out)

        assert shown(found) == shown(frame), table
        assert not found.duplicated(key).any()


def test_a_company_with_no_vendor_statement_reads_its_filings(lake):
    """Not one row from the vendor: every period comes from the SEC, with
    the day it could first be used."""
    _fact(lake, value=100.0)
    before = PointInTimeLake(lake, datetime(2023, 2, 19))
    assert before.get_statement_history("income_statement", "A.US").empty
    pit = PointInTimeLake(lake, datetime(2024, 1, 2))
    for rows in (
        pit.get_statement_history("income_statement", "A.US"),
        pit.get_statements_as_of("income_statement", "A.US", datetime(2024, 1, 2)),
    ):
        assert list(rows["revenue"]) == [100.0]
        assert list(rows["period_end"]) == [date(2022, 12, 31)]
        assert list(rows["available_date"]) == [date(2023, 2, 21)]


def test_the_known_columns_are_those_of_the_tables(lake):
    """The preview fills in the line items a view would overlay from them."""
    for table, columns in STATEMENT_COLUMNS.items():
        stored = lake.get_statement_versions(table, "A.US").columns
        assert sec_line_items(columns) == sec_line_items(stored)


def test_a_decision_with_nothing_new_reuses_the_merged_statement(lake, monkeypatch):
    """The merge runs once per filing, not once per decision day."""
    from stonks.store import statement_sources
    from stonks.store.pit import PitSession

    _vendor(lake, revenue=95.0)
    _fact(lake, value=100.0)
    _fact(
        lake,
        value=90.0,
        filed=date(2024, 2, 20),
        known=datetime(2024, 2, 20, 16),
        accession="0000000001-24-000001",
    )
    calls = []
    real = statement_sources.overlay_sec_figures
    monkeypatch.setattr(
        statement_sources,
        "overlay_sec_figures",
        lambda *a, **k: (calls.append(1), real(*a, **k))[1],
    )
    session = PitSession(lake)
    first = session.at(datetime(2024, 1, 2)).get_income_statement("A.US")
    first.loc[:, "revenue"] = -1.0  # a caller's edit never reaches the next decision
    again = session.at(datetime(2024, 1, 3)).get_income_statement("A.US")
    assert again.iloc[0]["revenue"] == 100.0
    assert len(calls) == 1
    after = session.at(datetime(2024, 3, 1)).get_income_statement("A.US")
    assert after.iloc[0]["revenue"] == 90.0
    assert len(calls) == 2


def test_a_quarter_end_balance_is_no_annual_row(lake):
    """An annual row comes from an annual report. With one a quarter, a
    growth over two years would compare June with March."""
    for end, form in (
        (date(2021, 12, 31), "10-K"),
        (date(2022, 3, 31), "10-Q"),
        (date(2022, 6, 30), "10-Q"),
        (date(2022, 12, 31), "10-K"),
    ):
        _fact(lake, item="total_assets", concept="us-gaap:Assets", start=None, end=end, form=form)
    rows = PointInTimeLake(lake, datetime(2024, 1, 2)).get_balance_sheet("A.US")
    ends = {f: [pd.Timestamp(p).date() for p in g] for f, g in rows.groupby("frequency").period_end}
    assert ends["A"] == [date(2022, 12, 31), date(2021, 12, 31)]
    assert len(ends["Q"]) == 4


def test_a_trailing_year_in_a_quarterly_report_is_no_annual_row(lake):
    _fact(lake, value=100.0)
    _fact(lake, value=110.0, start=date(2022, 7, 1), end=date(2023, 6, 30), form="10-Q")
    rows = PointInTimeLake(lake, datetime(2024, 1, 2)).get_income_statement("A.US")
    assert list(rows["revenue"]) == [100.0]
