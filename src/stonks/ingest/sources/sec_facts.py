"""SEC company facts as filed (REQ-LEAD-HIST-8).

``data.sec.gov/api/xbrl/companyfacts/CIK##########.json`` lists every
figure a company tagged in its XBRL filings, once for each filing that
reported it, with the filing's accession number, form and filing date. A
10-Q repeats last year's balance sheet, so most figures appear several
times with the same value. Where a later filing gives another value for the
same figure (same element, unit and period), the company corrected it.

:func:`parse_company_facts` keeps, per figure, the version as first filed
and each later change, in the order the market could see them:

- ``known_at`` is the filing's acceptance time when the submissions list
  gives it, else the day after the filing date (``known_at_basis`` says
  which, REQ-LEAD-HIST-9).
- The same figure twice in one filing is stored once.
- A later filing that repeats the current value adds nothing.

**The line item map.** :data:`LINE_ITEMS` maps the domain line items (the
lake's statement column names) to the US GAAP elements that carry them,
most common element first. It was written for Stonks from the public US
GAAP taxonomy. Element names are the taxonomy's vocabulary, not a vendor's.
Only mapped elements are stored, so the table stays small and every row
has a line item. Tags drift: when a company uses an element this map does
not list, its figure is missing, never wrong. Add the element here.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from functools import cache
from typing import Any

from stonks.ingest.filing_schemas import FiledFactRow, KnownAtBasis
from stonks.ingest.sources.base import DataSourceError

__all__ = ["LINE_ITEMS", "concept_line_items", "parse_company_facts"]

#: Domain line item -> the elements that carry it, most common first.
LINE_ITEMS: dict[str, tuple[str, ...]] = {
    # income statement
    "revenue": (
        "us-gaap:Revenues",
        "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
        "us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax",
        "us-gaap:SalesRevenueNet",
        "us-gaap:SalesRevenueGoodsNet",
        "us-gaap:SalesRevenueServicesNet",
    ),
    "cost_of_revenue": (
        "us-gaap:CostOfRevenue",
        "us-gaap:CostOfGoodsAndServicesSold",
        "us-gaap:CostOfGoodsSold",
    ),
    "gross_profit": ("us-gaap:GrossProfit",),
    "research_development": ("us-gaap:ResearchAndDevelopmentExpense",),
    "selling_general_administrative": ("us-gaap:SellingGeneralAndAdministrativeExpense",),
    "operating_income": ("us-gaap:OperatingIncomeLoss",),
    "interest_expense": ("us-gaap:InterestExpense",),
    "income_before_tax": (
        "us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ),
    "income_tax_expense": ("us-gaap:IncomeTaxExpenseBenefit",),
    "net_income": ("us-gaap:NetIncomeLoss",),
    "net_income_to_common": ("us-gaap:NetIncomeLossAvailableToCommonStockholdersBasic",),
    "eps_basic": ("us-gaap:EarningsPerShareBasic",),
    "eps_diluted": ("us-gaap:EarningsPerShareDiluted",),
    # balance sheet
    "total_assets": ("us-gaap:Assets",),
    "current_assets": ("us-gaap:AssetsCurrent",),
    "cash_and_equivalents": ("us-gaap:CashAndCashEquivalentsAtCarryingValue",),
    "inventory": ("us-gaap:InventoryNet",),
    "goodwill": ("us-gaap:Goodwill",),
    "total_liabilities": ("us-gaap:Liabilities",),
    "current_liabilities": ("us-gaap:LiabilitiesCurrent",),
    "accounts_payable": ("us-gaap:AccountsPayableCurrent",),
    "long_term_debt": ("us-gaap:LongTermDebtNoncurrent",),
    "retained_earnings": ("us-gaap:RetainedEarningsAccumulatedDeficit",),
    "total_stockholder_equity": ("us-gaap:StockholdersEquity",),
    "liabilities_and_stockholders_equity": ("us-gaap:LiabilitiesAndStockholdersEquity",),
    "common_stock_shares_outstanding": ("us-gaap:CommonStockSharesOutstanding",),
    # cash flow statement
    "operating_cash_flow": (
        "us-gaap:NetCashProvidedByUsedInOperatingActivities",
        "us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ),
    "investing_cash_flow": (
        "us-gaap:NetCashProvidedByUsedInInvestingActivities",
        "us-gaap:NetCashProvidedByUsedInInvestingActivitiesContinuingOperations",
    ),
    "financing_cash_flow": (
        "us-gaap:NetCashProvidedByUsedInFinancingActivities",
        "us-gaap:NetCashProvidedByUsedInFinancingActivitiesContinuingOperations",
    ),
    "capital_expenditures": ("us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",),
    "dividends_paid": ("us-gaap:PaymentsOfDividends", "us-gaap:PaymentsOfDividendsCommonStock"),
    "depreciation_amortization": (
        "us-gaap:DepreciationDepletionAndAmortization",
        "us-gaap:DepreciationAndAmortization",
    ),
    "stock_based_compensation": ("us-gaap:ShareBasedCompensation",),
}


@cache
def _by_concept() -> dict[str, str]:
    return {c: item for item, concepts in LINE_ITEMS.items() for c in concepts}


def concept_line_items() -> dict[str, str]:
    """``concept -> line item`` for every mapped element."""
    return dict(_by_concept())


def _day(text: Any) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _known(
    accession: str, filed: date, accepted: Mapping[str, datetime]
) -> tuple[datetime, KnownAtBasis]:
    stamp = accepted.get(accession)
    if stamp is not None:
        return stamp, "acceptance"
    following = filed + timedelta(days=1)
    return datetime(following.year, following.month, following.day), "filing_date"


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def parse_company_facts(
    payload: Mapping[str, Any], ticker: str, *, accepted: Mapping[str, datetime]
) -> list[FiledFactRow]:
    """The versions of every mapped figure in a company facts payload,
    oldest known first. ``accepted`` maps accession numbers to acceptance
    times (naive UTC)."""
    facts = payload.get("facts")
    if not isinstance(facts, Mapping):
        raise DataSourceError("the company facts payload has no facts")
    cik = str(payload.get("cik") or "").lstrip("0").zfill(10)
    mapped = _by_concept()
    rows: list[FiledFactRow] = []
    for taxonomy, elements in facts.items():
        if not isinstance(elements, Mapping):
            continue
        for element, body in elements.items():
            concept = f"{taxonomy}:{element}"
            item = mapped.get(concept)
            if item is None or not isinstance(body, Mapping):
                continue
            for unit, entries in (body.get("units") or {}).items():
                rows.extend(_versions(entries, ticker, cik, item, concept, str(unit), accepted))
    return sorted(rows, key=lambda r: (r.known_at, r.accession_number, r.concept, r.period_end))


def _versions(
    entries: Any,
    ticker: str,
    cik: str,
    item: str,
    concept: str,
    unit: str,
    accepted: Mapping[str, datetime],
) -> list[FiledFactRow]:
    """Per period, the first filed value and each later change."""
    candidates: dict[tuple[date | None, date], dict[str, FiledFactRow]] = {}
    for entry in entries if isinstance(entries, list) else []:
        row = _row(entry, ticker, cik, item, concept, unit, accepted)
        if row is None:
            continue
        per_filing = candidates.setdefault((row.period_start, row.period_end), {})
        # the same figure twice in one filing: the first one stands
        per_filing.setdefault(row.accession_number, row)
    out: list[FiledFactRow] = []
    for per_filing in candidates.values():
        last: float | None = None
        for row in sorted(per_filing.values(), key=lambda r: (r.known_at, r.accession_number)):
            if last is None or row.value != last:
                out.append(row)
                last = row.value
    return out


def _row(
    entry: Any,
    ticker: str,
    cik: str,
    item: str,
    concept: str,
    unit: str,
    accepted: Mapping[str, datetime],
) -> FiledFactRow | None:
    if not isinstance(entry, Mapping):
        return None
    end, filed = _day(entry.get("end")), _day(entry.get("filed"))
    accession, value = entry.get("accn"), entry.get("val")
    if (
        end is None
        or filed is None
        or not accession
        or not isinstance(value, int | float)
        or isinstance(value, bool)
    ):
        return None
    known_at, basis = _known(str(accession), filed, accepted)
    return FiledFactRow(
        ticker=ticker,
        issuer_cik=cik,
        line_item=item,
        concept=concept,
        unit=unit,
        period_start=_day(entry.get("start")),
        period_end=end,
        fiscal_year=_int(entry.get("fy")),
        fiscal_period=str(entry["fp"]) if entry.get("fp") else None,
        form=str(entry.get("form") or ""),
        accession_number=str(accession),
        filing_date=filed,
        known_at=known_at,
        known_at_basis=basis,
        value=float(value),
    )
