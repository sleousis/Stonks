"""How point in time a result's data is, per year (REQ-LEAD-HIST-2 to -4)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.lab.evidence import (
    YearCoverage,
    YearGrades,
    evidence_report,
    factor_coverage,
    member_coverage,
    years_text,
)
from stonks.store.lake import DuckDBLake


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    yield db
    db.close()


def _bars(lake, ticker, start, end):
    days = pd.bdate_range(start, end)
    lake.upsert_bars(
        pd.DataFrame(
            {
                "ticker": ticker,
                "timestamp": days,
                "open": 10.0,
                "high": 10.0,
                "low": 10.0,
                "close": 10.0,
                "adj_close": 10.0,
                "volume": 100,
            }
        ),
        Interval.DAY_1,
    )


def _statement(lake, ticker, period_end, filing_date, known_at):
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "period_end": period_end,
                    "frequency": "A",
                    "filing_date": filing_date,
                    "revenue": 1.0,
                }
            ]
        ),
        known_at=known_at,
    )


def test_years_text_joins_runs():
    assert years_text([2015, 2016, 2017, 2020]) == "2015 to 2017 and 2020"
    assert years_text([2019]) == "2019"
    assert years_text([2010, 2012, 2014]) == "2010, 2012 and 2014"


def test_a_year_is_point_in_time_when_most_values_are():
    good = YearGrades(2025, {"seen_live": 96, "loaded_later": 4})
    bad = YearGrades(2019, {"seen_live": 1, "loaded_later": 9})
    assert good.point_in_time and not bad.point_in_time
    assert bad.describe() == "2019: loaded later 90%, seen live 10%"


def test_statement_grades_per_year_and_the_sentence(lake):
    # 2023's report was loaded in 2026, 2024's was seen the day after filing
    _statement(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2026, 12, 1))
    _statement(lake, "A.US", date(2023, 12, 31), date(2024, 2, 20), datetime(2024, 2, 21))
    report = evidence_report(lake, ["A.US"], date(2023, 1, 1), date(2024, 12, 31))
    assert [(g.year, g.counts) for g in report.statements] == [
        (2023, {"loaded_later": 1}),
        (2024, {"seen_live": 1}),
    ]
    assert report.bad_years("statements") == [2023]
    assert report.sentence().startswith("Not point in time: statements in 2023.")


def test_old_sector_labels_count_as_assumed(lake):
    lake.con.execute(
        "INSERT INTO instrument_sector_versions VALUES"
        " ('A.US', 'Tech', NULL, TIMESTAMP '1970-01-01'),"
        " ('B.US', 'Energy', NULL, TIMESTAMP '2024-06-01')"
    )
    report = evidence_report(
        lake, ["A.US", "B.US"], date(2023, 1, 1), date(2024, 12, 31), tables=(), sectors=True
    )
    assert [(g.year, g.counts) for g in report.sectors] == [
        (2023, {"date_assumed": 2}),
        (2024, {"date_assumed": 1, "seen_live": 1}),
    ]
    assert "sector labels in 2023 to 2024" in report.sentence()


def test_estimates_count_only_from_the_first_stored_version(lake):
    lake.upsert_analyst_forecasts(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2025, 12, 31),
                    "period_relative": "current_year",
                }
            ]
        ),
        known_at=datetime(2024, 3, 1),
    )
    report = evidence_report(
        lake, ["A.US"], date(2023, 1, 1), date(2024, 12, 31), tables=("analyst_forecasts",)
    )
    assert [(g.year, g.counts) for g in report.estimates] == [(2024, {"seen_live": 1})]
    assert report.sentence() == "Every year is point in time."


def test_member_coverage_splits_active_and_delisted():
    rows = member_coverage(
        {"A.US": [2020, 2021], "B.US": [2020, 2021], "D.US": [2020, 2021]},
        {"A.US": {2020, 2021}, "B.US": {2020, 2021}, "D.US": {2021}},
        {"D.US"},
    )
    assert rows == [YearCoverage(2020, 2, 2, 1, 0), YearCoverage(2021, 2, 2, 1, 1)]
    assert rows[0].warn and rows[0].gap_points == 100.0
    assert not rows[1].warn


def test_statement_coverage_warns_on_delisted_names_without_values(lake):
    for t in ("A.US", "D.US"):
        _bars(lake, t, "2023-01-02", "2023-12-29")
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "D.US", "is_delisted": True, "delisted_date": date(2024, 1, 1)}])
    )
    _statement(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2023, 2, 21))
    report = evidence_report(lake, ["A.US", "D.US"], date(2023, 1, 1), date(2023, 12, 31))
    assert report.coverage == [YearCoverage(2023, 1, 1, 1, 0)]
    assert report.coverage[0].warn


def test_factor_coverage_per_year():
    scores = pd.DataFrame(
        {"A.US": [1.0, 2.0], "D.US": [float("nan"), 1.0]},
        index=pd.to_datetime(["2020-06-01", "2021-06-01"]),
    )
    rows = factor_coverage(scores, {"D.US"})
    assert rows == [YearCoverage(2020, 1, 1, 1, 0), YearCoverage(2021, 1, 1, 1, 1)]


def test_non_us_statements_name_the_first_live_date(lake):
    _statement(lake, "SAP.XETRA", date(2022, 12, 31), date(2023, 2, 20), datetime(2026, 12, 1))
    _statement(lake, "SAP.XETRA", date(2025, 12, 31), date(2026, 12, 2), datetime(2026, 12, 3))
    _statement(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2026, 12, 1))
    report = evidence_report(lake, ["SAP.XETRA", "A.US"], date(2023, 1, 1), date(2026, 12, 31))
    assert report.non_us is not None
    assert report.non_us.tickers == ("SAP.XETRA",)
    assert report.non_us.first_live == date(2026, 12, 3)
    sentence = report.non_us.sentence()
    assert sentence.startswith("Not point in time before 2026-12-03")
    assert "not clean" in sentence


def test_non_us_never_stored_live(lake):
    _statement(lake, "SAP.XETRA", date(2022, 12, 31), date(2023, 2, 20), datetime(2026, 12, 1))
    report = evidence_report(lake, ["SAP.XETRA"], date(2023, 1, 1), date(2024, 12, 31))
    assert report.non_us is not None and report.non_us.first_live is None
    assert "never stored live" in report.non_us.sentence()


class _ReadsStatements:
    data_tables = ("income_statement", "balance_sheet")


def test_the_lab_preflight_warns_on_years_not_point_in_time(lake):
    from stonks.backtest.costs import CostModelSettings
    from stonks.lab.dataset import LabDataset
    from stonks.lab.preflight import run_preflight

    for t in ("A.US", "D.US", "SAP.XETRA"):
        _bars(lake, t, "2023-01-02", "2023-12-29")
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "D.US", "is_delisted": True, "delisted_date": date(2024, 1, 1)}])
    )
    _statement(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2026, 12, 1))
    _statement(lake, "SAP.XETRA", date(2022, 12, 31), date(2023, 2, 20), datetime(2026, 12, 1))
    ds = LabDataset(
        lake=lake,
        universe=["A.US", "D.US", "SAP.XETRA"],
        start=date(2023, 1, 1),
        end=date(2023, 12, 29),
        costs=CostModelSettings.model_validate({"default": {"fee_bps": 1.0}}),
        benchmark="none",
    )
    issues = {i.code: i for i in run_preflight(ds, _ReadsStatements()).issues}
    assert issues["not_point_in_time"].message.startswith("Not point in time: statements in 2023")
    assert issues["not_point_in_time"].details["statements"] == ["2023: loaded later 100%"]
    assert "delisted" in issues["delisted_coverage"].message
    assert issues["non_us_not_point_in_time"].details["not_clean_before"] is None
    # a strategy that reads no statements gets none of these
    plain = {i.code for i in run_preflight(ds, object()).issues}
    assert not plain & {"not_point_in_time", "delisted_coverage", "non_us_not_point_in_time"}


def test_a_delisted_name_counts_only_in_years_it_traded():
    scores = pd.DataFrame(
        {"A.US": [1.0, 2.0], "D.US": [1.0, float("nan")]},
        index=pd.to_datetime(["2020-06-01", "2021-06-01"]),
    )
    present = pd.DataFrame(
        {"A.US": [True, True], "D.US": [True, False]}, index=scores.index
    )  # D.US was delisted in 2020: no 2021 gap is reported for it
    rows = factor_coverage(scores, {"D.US"}, present)
    assert rows == [YearCoverage(2020, 1, 1, 1, 1), YearCoverage(2021, 1, 1, 0, 0)]
    assert not any(r.warn for r in rows)


def _balance(lake, ticker, period_end, filing_date, known_at):
    lake.upsert_balance_sheet(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "period_end": period_end,
                    "frequency": "A",
                    "filing_date": filing_date,
                    "total_assets": 1.0,
                }
            ]
        ),
        known_at=known_at,
    )


def test_coverage_is_counted_per_statement_table(lake):
    """REQ-LEAD-HIST-3: each input the result reads is counted on its own,
    so a gap in one table is not hidden by another."""
    for t in ("A.US", "D.US"):
        _bars(lake, t, "2023-01-02", "2023-12-29")
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "D.US", "is_delisted": True, "delisted_date": date(2024, 1, 1)}])
    )
    for t in ("A.US", "D.US"):
        _statement(lake, t, date(2022, 12, 31), date(2023, 2, 20), datetime(2023, 2, 21))
    _balance(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2023, 2, 21))
    report = evidence_report(
        lake,
        ["A.US", "D.US"],
        date(2023, 1, 1),
        date(2023, 12, 31),
        tables=("income_statement", "balance_sheet"),
    )
    assert report.by_table == {
        "income_statement": [YearCoverage(2023, 1, 1, 1, 1)],
        "balance_sheet": [YearCoverage(2023, 1, 1, 1, 0)],
    }
    assert report.short_tables() == {"balance_sheet": [2023]}
    assert report.to_dict()["by_table"]["balance_sheet"][0]["warn"] is True


def test_the_preflight_names_the_table_with_the_delisted_gap(lake):
    from stonks.backtest.costs import CostModelSettings
    from stonks.lab.dataset import LabDataset
    from stonks.lab.preflight import run_preflight

    for t in ("A.US", "D.US"):
        _bars(lake, t, "2023-01-02", "2023-12-29")
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "D.US", "is_delisted": True, "delisted_date": date(2024, 1, 1)}])
    )
    for t in ("A.US", "D.US"):
        _statement(lake, t, date(2022, 12, 31), date(2023, 2, 20), datetime(2023, 2, 21))
    _balance(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2023, 2, 21))
    ds = LabDataset(
        lake=lake,
        universe=["A.US", "D.US"],
        start=date(2023, 1, 1),
        end=date(2023, 12, 29),
        costs=CostModelSettings.model_validate({"default": {"fee_bps": 1.0}}),
        benchmark="none",
    )
    report = run_preflight(ds, _ReadsStatements())
    issues = {i.code: i for i in report.issues}
    assert "balance sheet" in issues["delisted_coverage"].message
    assert issues["delisted_coverage"].details["tables"] == {"balance_sheet": [2023]}


def test_a_lab_result_always_carries_the_mix(lake):
    """REQ-LEAD-HIST-2: the per-year mix is shown even when every year is
    point in time, so a reader sees it is clean."""
    from stonks.backtest.costs import CostModelSettings
    from stonks.lab.dataset import LabDataset
    from stonks.lab.preflight import run_preflight

    _bars(lake, "A.US", "2023-01-02", "2023-12-29")
    _statement(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2023, 2, 21))
    ds = LabDataset(
        lake=lake,
        universe=["A.US"],
        start=date(2023, 1, 1),
        end=date(2023, 12, 29),
        costs=CostModelSettings.model_validate({"default": {"fee_bps": 1.0}}),
        benchmark="none",
    )
    report = run_preflight(ds, _ReadsStatements())
    assert "not_point_in_time" not in {i.code for i in report.issues}
    assert report.evidence is not None
    assert report.evidence["sentence"] == "Every year is point in time."
    assert report.evidence["statements"] == [
        {"year": 2023, "counts": {"seen_live": 1}, "total": 1, "point_in_time": True}
    ]
    assert report.to_dict()["evidence"]["sentence"] == "Every year is point in time."
    # nothing read from statements: no evidence at all
    assert run_preflight(ds, object()).evidence is None


def test_strategy_evidence_for_any_backtest(lake):
    from stonks.lab.evidence import strategy_evidence

    _bars(lake, "A.US", "2023-01-02", "2023-12-29")
    _statement(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2026, 12, 1))
    found = strategy_evidence(
        lake, _ReadsStatements(), None, ["A.US"], date(2023, 1, 1), date(2023, 12, 29)
    )
    assert found is not None
    assert found["sentence"].startswith("Not point in time: statements in 2023")
    assert (
        strategy_evidence(lake, object(), None, ["A.US"], date(2023, 1, 1), date(2023, 12, 29))
        is None
    )


def test_a_strategy_reading_sector_labels_gets_them_graded(lake):
    from stonks.lab.evidence import strategy_evidence

    class _ReadsSectors:
        data_tables = ("instrument_sector_versions",)

    lake.con.execute(
        "INSERT INTO instrument_sector_versions VALUES"
        " ('A.US', 'Tech', NULL, TIMESTAMP '1970-01-01')"
    )
    found = strategy_evidence(
        lake, _ReadsSectors(), None, ["A.US"], date(2023, 1, 1), date(2023, 12, 31)
    )
    assert found is not None
    assert found["sectors"] == [
        {"year": 2023, "counts": {"date_assumed": 1}, "total": 1, "point_in_time": False}
    ]
    assert "sector labels in 2023" in found["sentence"]


def test_quant_value_declares_what_it_reads():
    from stonks.strategies.examples.quant_value import QuantValue

    assert {"income_statement", "instrument_sector_versions"} <= set(QuantValue.data_tables)


def _filed_fact(lake, ticker, item, concept, value, *, end=date(2022, 12, 31), start=None):
    n = lake.con.execute("SELECT count(*) FROM filed_fact_versions").fetchone()[0]
    lake.con.execute(
        "INSERT INTO filed_fact_versions (ticker, issuer_cik, line_item, concept, unit,"
        " period_start, period_end, form, accession_number, filing_date, known_at,"
        " known_at_basis, value, source, natural_key)"
        " VALUES (?, '1', ?, ?, 'USD', ?, ?, '10-K', 'a', DATE '2023-02-20',"
        " TIMESTAMP '2023-02-20 16:00', 'acceptance', ?, 'edgar', ?)",
        [ticker, item, concept, start, end, value, f"n{n}"],
    )


def test_figures_as_filed_count_as_filed_and_the_vendor_only_where_it_fills(lake):
    """A decision reads the SEC's figure in place of the vendor's
    (REQ-LEAD-HIST-12), so the shares count values, each once."""
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2022, 12, 31),
                    "frequency": "A",
                    "filing_date": date(2023, 2, 20),
                    "currency": "USD",
                    "revenue": 95.0,
                    "net_income": 9.0,
                    "ebit": 12.0,
                }
            ]
        ),
        known_at=datetime(2026, 12, 1),
    )
    year = date(2022, 1, 1)
    # the SEC stamps the real year end, a few days before the vendor's
    _filed_fact(
        lake, "A.US", "revenue", "us-gaap:Revenues", 100.0, start=year, end=date(2022, 12, 28)
    )
    _filed_fact(lake, "A.US", "gross_profit", "us-gaap:GrossProfit", 40.0, start=year)
    report = evidence_report(
        lake, ["A.US"], date(2023, 1, 1), date(2023, 12, 31), tables=("income_statement",)
    )
    # revenue and gross profit as filed, net income and EBIT from the vendor
    assert [(g.year, g.counts) for g in report.statements] == [
        (2023, {"as_filed": 2, "loaded_later": 2})
    ]


def test_a_delisted_name_with_only_figures_as_filed_has_a_value(lake):
    for t in ("A.US", "D.US"):
        _bars(lake, t, "2023-01-02", "2023-12-29")
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "D.US", "is_delisted": True, "delisted_date": date(2024, 1, 1)}])
    )
    _statement(lake, "A.US", date(2022, 12, 31), date(2023, 2, 20), datetime(2023, 2, 21))
    _filed_fact(lake, "D.US", "revenue", "us-gaap:Revenues", 5.0, start=date(2022, 1, 1))
    report = evidence_report(
        lake, ["A.US", "D.US"], date(2023, 1, 1), date(2023, 12, 31), tables=("income_statement",)
    )
    assert report.coverage == [YearCoverage(2023, 1, 1, 1, 1)]
    assert not report.coverage[0].warn
    assert report.sentence() == "Every year is point in time."


def test_dollar_figures_of_a_company_that_reports_in_yuan_are_not_counted(lake):
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": "C.US",
                    "period_end": date(2022, 12, 31),
                    "frequency": "A",
                    "filing_date": date(2023, 2, 20),
                    "currency": "CNY",
                    "revenue": 700.0,
                }
            ]
        ),
        known_at=datetime(2026, 12, 1),
    )
    _filed_fact(lake, "C.US", "revenue", "us-gaap:Revenues", 100.0, start=date(2022, 1, 1))
    report = evidence_report(
        lake, ["C.US"], date(2023, 1, 1), date(2023, 12, 31), tables=("income_statement",)
    )
    assert [(g.year, g.counts) for g in report.statements] == [(2023, {"loaded_later": 1})]
