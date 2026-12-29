"""Quarters worked out from the figures a company filed (REQ-LEAD-HIST-12).

A quarterly report prints cash flows from the start of the year, and nobody
files a fourth quarter. Both follow from the filed spans, and are known when
the last of the two inputs is (P12)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.store.filed_quarters import with_worked_out_quarters
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake
from stonks.store.statement_sources import sec_figures, sec_figures_sql

REVENUE = ("revenue", "us-gaap:Revenues")
CASH = ("operating_cash_flow", "us-gaap:NetCashProvidedByUsedInOperatingActivities")
#: The reports of 2022, the last day of their span and the day they were filed.
REPORTS = {
    3: (date(2022, 3, 31), date(2022, 5, 2), "10-Q"),
    6: (date(2022, 6, 30), date(2022, 8, 1), "10-Q"),
    9: (date(2022, 9, 30), date(2022, 11, 1), "10-Q"),
    12: (date(2022, 12, 31), date(2023, 2, 20), "10-K"),
}


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    yield db
    db.close()


def _fact(months: int, value: float, item: tuple[str, str] = REVENUE, **over: Any) -> dict:
    """The figure from 1 January over ``months`` months, as first filed."""
    end, filed, form = REPORTS[months]
    row = {
        "ticker": "A.US",
        "issuer_cik": "0000000001",
        "line_item": item[0],
        "concept": item[1],
        "unit": "USD",
        "period_start": date(2022, 1, 1),
        "period_end": end,
        "form": form,
        "accession_number": f"0000000001-{filed:%y}-{months:06d}",
        "filing_date": filed,
        "known_at": datetime.combine(filed, datetime.min.time()) + timedelta(hours=16),
        "known_at_basis": "acceptance",
        "value": value,
        "source": "edgar",
    }
    row.update(over)
    if "filing_date" in over and "known_at" not in over:
        row["known_at"] = datetime.combine(over["filing_date"], datetime.min.time())
    return row


def _load(lake: DuckDBLake, *rows: dict) -> None:
    lake.upsert_filed_facts(pd.DataFrame(list(rows)))


def _quarters(lake: DuckDBLake, day: date, table: str, item: str) -> dict[date, float]:
    view = PointInTimeLake(lake, datetime.combine(day, datetime.min.time()))
    rows = getattr(view, f"get_{table}")("A.US")
    rows = rows.loc[(rows["frequency"] == "Q") & rows[item].notna()]
    return {pd.Timestamp(e).date(): v for e, v in zip(rows["period_end"], rows[item], strict=True)}


def test_the_fourth_quarter_is_the_year_less_nine_months_from_the_last_filing(lake):
    _load(lake, _fact(9, 70.0), _fact(12, 100.0))
    q4 = date(2022, 12, 31)
    assert q4 not in _quarters(lake, date(2023, 2, 19), "income_statement", "revenue")
    assert _quarters(lake, date(2023, 2, 21), "income_statement", "revenue") == {q4: 30.0}
    view = PointInTimeLake(lake, datetime(2023, 3, 1))
    sources = view.statement_sources("income_statement", "A.US")
    quarter = sources.loc[sources["frequency"] == "Q"].iloc[0]
    assert (quarter["source"], quarter["accession_number"]) == ("sec", "0000000001-23-000012")


def test_cash_flow_quarters_come_out_of_the_year_to_date(lake):
    _load(lake, *(_fact(m, v, CASH) for m, v in ((3, 10.0), (6, 25.0), (9, 45.0), (12, 70.0))))
    got = _quarters(lake, date(2023, 3, 1), "cash_flow_statement", "operating_cash_flow")
    assert got == {
        date(2022, 3, 31): 10.0,
        date(2022, 6, 30): 15.0,
        date(2022, 9, 30): 20.0,
        date(2022, 12, 31): 25.0,
    }


def test_a_worked_out_quarter_replaces_the_vendors_value(lake):
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2022, 12, 31),
                    "frequency": "Q",
                    "filing_date": date(2023, 2, 20),
                    "revenue": 31.0,
                }
            ]
        )
    )
    _load(lake, _fact(9, 70.0), _fact(12, 100.0))
    got = _quarters(lake, date(2023, 3, 1), "income_statement", "revenue")
    assert got == {date(2022, 12, 31): 30.0}


def test_a_quarter_the_company_printed_wins(lake):
    printed = _fact(12, 29.5, period_start=date(2022, 10, 1), filing_date=date(2023, 4, 3))
    _load(lake, _fact(9, 70.0), _fact(12, 100.0), printed)
    q4 = date(2022, 12, 31)
    assert _quarters(lake, date(2023, 3, 1), "income_statement", "revenue") == {q4: 30.0}
    assert _quarters(lake, date(2023, 5, 1), "income_statement", "revenue") == {q4: 29.5}


@pytest.mark.parametrize(
    "other",
    [
        {"unit": "EUR"},
        {"concept": "us-gaap:SalesRevenueNet"},
        {"issuer_cik": "0000000002"},
        {"period_start": date(2022, 2, 1)},
    ],
)
def test_two_currencies_elements_companies_or_starts_are_never_subtracted(other):
    facts = pd.DataFrame([_fact(9, 70.0, **other), _fact(12, 100.0)])
    assert not with_worked_out_quarters(facts)["worked_out"].any()


def test_figures_per_share_are_never_subtracted():
    eps = ("eps_diluted", "us-gaap:EarningsPerShareDiluted")
    facts = pd.DataFrame([_fact(m, 1.0, eps, unit="USD/shares") for m in (3, 6, 9, 12)])
    assert not with_worked_out_quarters(facts)["worked_out"].any()


def test_one_corrected_input_leaves_the_quarter_empty_until_both_are(lake):
    """The nine months without a sold business, and the year still with it:
    their difference is no quarter."""
    nine = _fact(9, 60.0, filing_date=date(2023, 11, 1), accession_number="0000000001-23-000099")
    year = _fact(12, 85.0, filing_date=date(2024, 2, 20), accession_number="0000000001-24-000012")
    _load(lake, _fact(9, 70.0), _fact(12, 100.0), nine, year)
    q4 = date(2022, 12, 31)
    assert _quarters(lake, date(2023, 6, 1), "income_statement", "revenue") == {q4: 30.0}
    assert _quarters(lake, date(2023, 12, 1), "income_statement", "revenue") == {}
    assert _quarters(lake, date(2024, 3, 1), "income_statement", "revenue") == {q4: 25.0}


def test_a_second_correction_of_the_year_alone_empties_the_quarter_again(lake):
    """The next annual report still prints the year, no report prints its
    nine months again, so a second correction stands on a basis of its own."""
    nine = _fact(9, 60.0, filing_date=date(2023, 11, 1), accession_number="0000000001-23-000099")
    year = _fact(12, 85.0, filing_date=date(2024, 2, 20), accession_number="0000000001-24-000012")
    again = _fact(12, 65.0, filing_date=date(2025, 2, 20), accession_number="0000000001-25-000012")
    _load(lake, _fact(9, 70.0), _fact(12, 100.0), nine, year, again)
    q4 = date(2022, 12, 31)
    assert _quarters(lake, date(2025, 2, 1), "income_statement", "revenue") == {q4: 25.0}
    assert _quarters(lake, date(2025, 3, 1), "income_statement", "revenue") == {}
    query = sec_figures_sql("income_statement", ["revenue"])
    found = lake.con.execute(query, {"tickers": ["A.US"]}).df()
    assert list(found["frequency"]) == ["A"]


def test_the_quarter_printed_first_wins_when_two_starts_are_printed(lake):
    """A later filing may print the quarter from another day. The worked-out
    figure still gives way to the first one."""
    first = _fact(12, 29.5, period_start=date(2022, 10, 1), filing_date=date(2023, 4, 3))
    later = _fact(12, 29.0, period_start=date(2022, 9, 30), filing_date=date(2024, 4, 3))
    _load(lake, _fact(9, 70.0), _fact(12, 100.0), first, later)
    q4 = date(2022, 12, 31)
    assert _quarters(lake, date(2023, 5, 1), "income_statement", "revenue") == {q4: 29.5}


def test_a_correction_before_the_year_was_filed_counts(lake):
    _load(lake, _fact(9, 70.0), _fact(9, 66.0, filing_date=date(2023, 1, 5)), _fact(12, 100.0))
    got = _quarters(lake, date(2023, 3, 1), "income_statement", "revenue")
    assert got == {date(2022, 12, 31): 34.0}


def test_no_facts_give_no_quarters(lake):
    assert with_worked_out_quarters(lake.get_filed_facts(["A.US"])).empty


@pytest.mark.parametrize("seed", range(6))
def test_the_query_and_the_frame_work_out_the_same_quarters(lake, seed):
    """Screens read many names with a query, a decision reads one with a
    frame. One rule, at any day, corrections and printed quarters included."""
    rng = np.random.default_rng(seed)
    rows = []
    for item in (REVENUE, CASH, ("revenue", "us-gaap:SalesRevenueNet")):
        for months in (3, 6, 9, 12):
            for turn in range(int(rng.integers(0, 4))):
                filed = REPORTS[months][1] + timedelta(days=int(turn * rng.integers(1, 200)))
                rows.append(
                    _fact(
                        months,
                        float(rng.integers(1, 1000)),
                        item,
                        filing_date=filed,
                        accession_number=f"0000000001-{len(rows):08d}",
                    )
                )
                if rng.random() < 0.3:  # the quarter itself, printed
                    end = REPORTS[months][0]
                    start = end - timedelta(days=int(rng.integers(88, 93)))
                    rows.append({**rows[-1], "period_start": start, "value": 7.0})
    _load(lake, *rows)
    versions = lake.get_filed_facts(["A.US"])
    every = with_worked_out_quarters(versions)
    assert every["worked_out"].any()
    columns = ["revenue", "operating_cash_flow"]
    shown = ["period_end", "frequency", "line_item", "value", "accession_number", "filing_date"]
    for at in pd.date_range("2022-05-01", "2024-08-01", freq="17D"):
        known = pd.DataFrame(every.loc[every["known_at"] <= at])
        query = sec_figures_sql("income_statement", columns, known=f"known_at <= TIMESTAMP '{at}'")
        found = lake.con.execute(query, {"tickers": ["A.US"]}).df()
        wanted = sec_figures(known, "income_statement", columns)
        assert _shown(found, shown) == _shown(wanted, shown), at
        # what later filings say changes nothing about an earlier day (P12)
        then = pd.DataFrame(versions.loc[versions["known_at"] <= at])
        alone = sec_figures(with_worked_out_quarters(then), "income_statement", columns)
        assert _shown(alone, shown) == _shown(wanted, shown), at


def _shown(frame: pd.DataFrame, columns: list[str]) -> list[tuple]:
    days = {c: pd.to_datetime(frame[c]) for c in ("period_end", "filing_date")}
    return sorted(frame.assign(**days)[columns].itertuples(index=False, name=None))
