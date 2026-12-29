"""Quarters, years, the last twelve months and ratios from the figures a
company filed, and from nothing else (REQ-LEAD-HIST-12)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest

from stonks.store.filed_accounts import RATIOS, filed_accounts

ELEMENTS = {
    "revenue": "us-gaap:Revenues",
    "gross_profit": "us-gaap:GrossProfit",
    "net_income": "us-gaap:NetIncomeLoss",
    "operating_cash_flow": "us-gaap:NetCashProvidedByUsedInOperatingActivities",
    "capital_expenditures": "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",
    "total_assets": "us-gaap:Assets",
    "total_stockholder_equity": "us-gaap:StockholdersEquity",
    "eps_diluted": "us-gaap:EarningsPerShareDiluted",
}
BALANCES = ("total_assets", "total_stockholder_equity")
ENDS = {3: (3, 31), 6: (6, 30), 9: (9, 30), 12: (12, 31)}


def _row(year: int, months: int, item: str, value: float, **over: Any) -> dict[str, Any]:
    end = date(year, *ENDS[months])
    filed = end + timedelta(days=50 if months == 12 else 32)
    return {
        "ticker": "A.US",
        "issuer_cik": "0000000001",
        "line_item": item,
        "concept": ELEMENTS[item],
        "unit": "USD/shares" if item == "eps_diluted" else "USD",
        "period_start": None if item in BALANCES else date(year, 1, 1),
        "period_end": end,
        "fiscal_year": year,
        "fiscal_period": None,
        "form": "10-K" if months == 12 else "10-Q",
        "accession_number": f"0000000001-{year}-{months:02d}",
        "filing_date": filed,
        "known_at": datetime.combine(filed, datetime.min.time()),
        "known_at_basis": "acceptance",
        "value": value,
        **over,
    }


def _to_date(year: int, item: str, *values: float, **over: Any) -> list[dict[str, Any]]:
    """A figure from the start of ``year`` over 3, 6, 9 and 12 months."""
    return [_row(year, m, item, v, **over) for m, v in zip(ENDS, values, strict=False)]


def test_the_last_twelve_months_are_four_quarters_and_name_every_filing():
    rows = _to_date(2023, "revenue", 10, 30, 60, 100) + _to_date(2024, "revenue", 20, 50)
    accounts = filed_accounts(pd.DataFrame(rows))
    trailing = accounts.trailing_year
    assert trailing is not None and trailing.period_end == date(2024, 6, 30)
    # the year 2023 less its first half, and the first half of 2024
    assert trailing.figures["revenue"].value == 120
    assert trailing.figures["revenue"].worked_out
    assert trailing.figures["revenue"].filings == [
        f"0000000001-{n}" for n in ("2024-06", "2024-03", "2023-12", "2023-09", "2023-06")
    ]
    assert trailing.filing_date == date(2024, 8, 1)
    assert [q.figures["revenue"].value for q in accounts.quarters] == [30, 20, 40, 30, 20, 10]
    assert [q.figures["revenue"].worked_out for q in accounts.quarters] == [
        *(True, False),
        *(True, True, True, False),
    ]
    assert [y.figures["revenue"].value for y in accounts.years] == [100]
    named = {f.accession_number: f for f in accounts.filings}
    assert named["0000000001-2023-12"].form == "10-K"
    assert named["0000000001-2023-12"].filing_date == date(2024, 2, 19)


def test_a_year_that_just_ended_is_read_as_printed():
    accounts = filed_accounts(pd.DataFrame(_to_date(2023, "revenue", 10, 30, 60, 100)))
    assert accounts.trailing_year is not None
    got = accounts.trailing_year.figures["revenue"]
    assert (got.value, got.worked_out, got.filings) == (100, False, ["0000000001-2023-12"])


def test_ratios_use_the_twelve_months_and_the_balance_at_their_end():
    rows = [
        *_to_date(2023, "revenue", 10, 30, 60, 100),
        *_to_date(2023, "net_income", 1, 3, 6, 10),
        *_to_date(2023, "operating_cash_flow", 2, 6, 12, 20),
        *_to_date(2023, "capital_expenditures", 1, 2, 3, 5),
        _row(2023, 9, "total_stockholder_equity", 1.0),
        _row(2023, 12, "total_stockholder_equity", 50.0),
        _row(2023, 12, "total_assets", 200.0),
    ]
    accounts = filed_accounts(pd.DataFrame(rows))
    assert accounts.trailing_year is not None
    ratios = accounts.trailing_year.ratios
    assert {k: v.ratio for k, v in ratios.items()} == {
        "net_margin": 0.1,
        "free_cash_flow_margin": 0.15,
        "return_on_equity": 0.2,
        "return_on_assets": 0.05,
    }
    assert ratios["return_on_equity"].lines == ["net_income", "total_stockholder_equity"]
    assert ratios["return_on_equity"].filings == ["0000000001-2023-12"]
    assert accounts.trailing_year.figures["capital_expenditures"].value == -5


@pytest.mark.parametrize("under", [0.0, -5.0])
def test_a_ratio_never_divides_by_nothing_or_less(under):
    rows = [
        *_to_date(2023, "net_income", 1, 3, 6, 10),
        _row(2023, 12, "total_stockholder_equity", under),
    ]
    accounts = filed_accounts(pd.DataFrame(rows))
    assert accounts.trailing_year is not None and accounts.trailing_year.ratios == {}


def test_two_currencies_are_never_mixed():
    """A company that files in euros translates its last year into dollars."""
    rows = [
        *_to_date(2023, "revenue", 10, 30, 60, 100, unit="EUR"),
        *_to_date(2023, "net_income", 1, 3, 6, 10, unit="EUR"),
        _row(2023, 12, "revenue", 110.0),
        _row(2023, 12, "total_assets", 220.0),
    ]
    accounts = filed_accounts(pd.DataFrame(rows))
    assert accounts.currency == "EUR"
    assert accounts.trailing_year is not None
    assert accounts.trailing_year.figures["revenue"].value == 100
    assert accounts.trailing_year.figures["revenue"].currency == "EUR"
    assert "total_assets" not in accounts.trailing_year.figures
    assert "return_on_assets" not in accounts.trailing_year.ratios


def test_two_elements_are_never_added_up():
    """The company moved to another element for its sales in 2024."""
    other = "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"
    rows = [
        *_to_date(2023, "revenue", 10, 30, 60, 100),
        *_to_date(2024, "revenue", 20, 50, concept=other),
        *_to_date(2023, "net_income", 1, 3, 6, 10),
        *_to_date(2024, "net_income", 2, 5),
    ]
    accounts = filed_accounts(pd.DataFrame(rows))
    assert accounts.trailing_year is not None
    assert accounts.trailing_year.figures["net_income"].value == 12
    assert "revenue" not in accounts.trailing_year.figures
    assert "net_margin" not in accounts.trailing_year.ratios


def test_a_missing_quarter_leaves_the_twelve_months_empty():
    rows = [
        *_to_date(2023, "revenue", 10, 30),  # neither nine months nor the year
        *_to_date(2024, "revenue", 20, 50),
    ]
    accounts = filed_accounts(pd.DataFrame(rows))
    assert accounts.trailing_year is None
    assert [q.period_end for q in accounts.quarters][:2] == [date(2024, 6, 30), date(2024, 3, 31)]


def test_earnings_per_share_are_shown_as_printed_and_never_added_up():
    rows = _to_date(2023, "eps_diluted", 0.1, 0.3, 0.6, 1.0)
    rows += _to_date(2024, "eps_diluted", 0.2) + _to_date(2023, "revenue", 10, 30, 60, 100)
    rows += _to_date(2024, "revenue", 20)
    accounts = filed_accounts(pd.DataFrame(rows))
    assert accounts.years[0].figures["eps_diluted"].value == 1.0
    assert accounts.years[0].figures["eps_diluted"].currency == "USD"
    assert accounts.trailing_year is not None
    assert set(accounts.trailing_year.figures) == {"revenue"}


def test_no_facts_give_empty_accounts():
    empty = pd.DataFrame(_to_date(2023, "revenue", 1)).iloc[:0]
    accounts = filed_accounts(empty)
    assert (accounts.currency, accounts.quarters, accounts.trailing_year) == (None, [], None)


def test_every_ratio_reads_lines_the_filings_can_hold():
    from stonks.ingest.sources.sec_facts import LINE_ITEMS

    assert all(line in LINE_ITEMS for over, under in RATIOS.values() for line in (*over, under))
