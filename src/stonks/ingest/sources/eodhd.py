"""EODHD data source.

Two parts, cleanly separable:
  - pure response parsers (``parse_*_response`` / ``parse_*_from_fundamentals``)
    — unit-testable with captured fixtures, no HTTP.
  - :class:`EodhdDataSource` — the HTTP client that calls the API and hands the
    JSON to those parsers.

Free-tier responses for restricted endpoints come back as a plain-text error
message; we detect them and raise :class:`EodhdFreeTierError` so the pipeline
can record the failure cleanly.

Why not the official ``eodhd`` PyPI SDK? Evaluated; it is a thin wrapper that
(a) silently swallows all HTTP errors and returns empty ``{}`` — there is no
way for us to distinguish a free-tier 403 from a genuinely empty response,
breaking our ``EodhdFreeTierError`` domain signal; (b) has no retry/backoff
and no concurrency — our ``fetch_metadata`` runs five endpoints in parallel,
roughly 5× faster; (c) pulls in ~100 MB of transitive deps (matplotlib,
pillow, websockets) that we don't need. This custom client is ~270 LOC,
injectable-session-friendly for tests, and has full coverage.

Vendor-specific vocabulary is normalized at parse time — see the
``_BEFORE_AFTER_MARKET_MAP``, ``_PERIOD_RELATIVE_MAP``, and
``_SECURITY_TYPE_MAP`` translations.

Share volume: the vendor restates the daily volume for later splits and
leaves the close as traded, so the client asks for the splits when an answer
shows that something moved since, and returns the volume as traded
(``ingest/share_volume.py``). The pure parsers label their rows
``split_adjusted``, and the pipeline refuses such rows.

Things to keep in mind
----------------------
- **Full API catalog**: ``https://eodhd.com/financial-apis/`` is the vendor's
  top-level index of every endpoint they expose (prices, fundamentals, news,
  options, macro, crypto, screener, websockets, …). Each tile links to the
  per-endpoint docs page with the URL shape, query params, response example,
  and credit cost. When extending this adapter — or evaluating whether
  EODHD covers a new domain we want to ingest — start here rather than
  guessing endpoint paths or scraping individual articles in isolation.
- **Bulk EOD / splits / dividends endpoint** (not yet wired up):
  ``https://eodhd.com/api/eod-bulk-last-day/{EXCHANGE}`` returns one
  full-exchange snapshot per request (optionally ``?type=splits`` or
  ``?type=dividends``). Cost is a flat 100 API calls for the whole
  exchange vs. 1 per ticker on the per-symbol endpoints, so for daily
  market-wide refreshes it is dramatically cheaper than looping over
  ``fetch_prices`` / ``fetch_dividends`` / ``fetch_splits`` per ticker.
  Caveats: the ``symbols=`` filter only applies to EOD (splits/dividends
  ignore it), ``filter=extended`` data only covers the last 30 days, and
  it is a single-day snapshot — backfilling history still needs the
  per-ticker endpoints. Skipped for now to avoid adding a parallel
  ingestion path; revisit when daily full-universe refreshes become a
  bottleneck.
- **Bulk fundamentals endpoints** (not yet wired up): EODHD also exposes
  exchange-wide bulk variants for fundamentals (and related metadata) that
  return one snapshot covering the whole exchange per call rather than one
  call per ticker. Same trade-off as the bulk EOD endpoint above — much
  cheaper for full-universe refreshes, but adds a parallel ingestion path.
  Worth revisiting if per-ticker ``fetch_fundamentals`` / ``fetch_metadata``
  fan-out becomes the dominant cost as the universe grows.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from types import MappingProxyType
from typing import Any, ClassVar, Literal

import numpy as np
import pandas as pd
import requests
from pydantic import BaseModel, ValidationError

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.clock import today as utc_today
from stonks.core.corporate_actions import Split
from stonks.core.countries import country_code
from stonks.core.interval import Interval
from stonks.core.types import AssetClass
from stonks.ingest.calendar_schemas import DividendEventRow, EarningsEventRow, EconomicEventRow
from stonks.ingest.ensure_settings import EodhdCallCosts
from stonks.ingest.key_refusals import key_fingerprint
from stonks.ingest.metadata_bundle import (
    COMPANY_PARTS,
    METADATA_PARTS,
    CompanyData,
    CompanyPart,
    MetadataBundle,
)
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.ingest.redact import format_exception, redact_exception, redact_secrets
from stonks.ingest.reference_schemas import (
    ExchangeDetailsRow,
    IdentifierPage,
    IndexComponentsRow,
    IpoEventRow,
    SplitEventRow,
    TreasuryCurve,
    TreasuryRateRow,
)
from stonks.ingest.schemas import (
    AnalystForecastRow,
    AnalystRatingsRow,
    BalanceSheetRow,
    BondIssuerKind,
    BondKind,
    BondProfileRow,
    CashFlowStatementRow,
    CommodityContractKind,
    CommodityContractRow,
    CrossListingRow,
    CryptoConsensusType,
    CryptoProfileRow,
    DividendRow,
    EarningsAnnouncementRow,
    EmployeeCountRow,
    EsgActivityRow,
    EsgSnapshotRow,
    ExchangeInfo,
    FinancialStatementsBundle,
    FundHoldingRow,
    FxRateRow,
    IncomeStatementRow,
    InsiderTransactionRow,
    InstitutionalHolderRow,
    IntradayBar,
    MacroIndicatorRow,
    MacroPeriod,
    MarketCapRow,
    NewsArticleRow,
    NewsSentimentRow,
    OfficerRow,
    RawPriceBar,
    SharesOutstandingRow,
    StatementFrequency,
    StockSplitRow,
    SymbolListing,
    TickerProfile,
    TickerSnapshotRow,
)
from stonks.ingest.share_volume import (
    may_hold_split,
    split_events,
    unexplained_move,
    volume_as_traded,
)
from stonks.ingest.sources.base import (
    ApiUsage,
    DataSource,
    DataSourceError,
    KeyRefusedError,
    PlanLacksDataError,
    QuotaExceededError,
    RequestMeter,
    SchemaDriftError,
    SourceUnavailableError,
    UnknownSymbolError,
    UnsupportedCapabilityError,
    UnsupportedIntervalError,
    is_transient,
    read_json_capped,
)
from stonks.ingest.sources.eodhd_options import fetch_option_quotes
from stonks.logging import get_logger

# Substrings (case-insensitive) that EODHD returns in plain-text bodies when
# the caller's free tier blocks an endpoint. Add new markers here as we
# encounter them — keeping a tuple lets ``_check_free_tier`` map any of them
# to the same domain exception without reshaping callers.
_FREE_TIER_MARKERS: tuple[str, ...] = (
    "only eod data allowed",
    "demo api",
    "this api endpoint is paid only",
    "paid plan",
)
_FREE_TIER_WARNING_KEY = "warning"
#: Words in a 403 body that mean the key itself was refused, not the plan.
_KEY_REFUSED_MARKERS: tuple[str, ...] = (
    "unauthenticated",
    "unauthorized",
    "invalid api",
    "invalid token",
    "wrong api",
    "api token",
    "api key",
)

# EODHD's frequency keys → canonical literal. Iteration order matches the
# vendor's two sub-objects under each statement section.
_FREQUENCY_MAP: dict[str, StatementFrequency] = {"quarterly": "Q", "yearly": "A"}

# Vendor camelCase line item → canonical snake_case column. One map per
# statement; the map is the single source of truth that pairs the EODHD
# field names with our schema fields. Keys not present in the map are
# silently skipped at parse time (vendor adds new fields all the time —
# they land in the lake only after we've consciously added a column).
_INCOME_LINE_ITEMS: dict[str, str] = {
    "totalRevenue": "revenue",
    "costOfRevenue": "cost_of_revenue",
    "grossProfit": "gross_profit",
    "researchDevelopment": "research_development",
    "sellingGeneralAdministrative": "selling_general_administrative",
    "sellingAndMarketingExpenses": "selling_marketing_expenses",
    "otherOperatingExpenses": "other_operating_expenses",
    "totalOperatingExpenses": "total_operating_expenses",
    "operatingIncome": "operating_income",
    "interestIncome": "interest_income",
    "interestExpense": "interest_expense",
    "netInterestIncome": "net_interest_income",
    "nonOperatingIncomeNetOther": "non_operating_income_other",
    "totalOtherIncomeExpenseNet": "total_other_income_expense_net",
    "incomeBeforeTax": "income_before_tax",
    "incomeTaxExpense": "income_tax_expense",
    "taxProvision": "tax_provision",
    "minorityInterest": "minority_interest",
    "netIncomeFromContinuingOps": "net_income_continuing",
    "discontinuedOperations": "discontinued_operations",
    "extraordinaryItems": "extraordinary_items",
    "nonRecurring": "non_recurring",
    "otherItems": "other_items",
    "effectOfAccountingCharges": "effect_of_accounting_charges",
    "netIncome": "net_income",
    "netIncomeApplicableToCommonShares": "net_income_to_common",
    "preferredStockAndOtherAdjustments": "preferred_stock_adjustments",
    "ebit": "ebit",
    "ebitda": "ebitda",
    "depreciationAndAmortization": "depreciation_amortization",
    "reconciledDepreciation": "reconciled_depreciation",
}
_BALANCE_LINE_ITEMS: dict[str, str] = {
    "totalAssets": "total_assets",
    "totalCurrentAssets": "current_assets",
    "cash": "cash",
    "cashAndEquivalents": "cash_and_equivalents",
    "cashAndShortTermInvestments": "cash_and_short_term_investments",
    "shortTermInvestments": "short_term_investments",
    "netReceivables": "net_receivables",
    "inventory": "inventory",
    "otherCurrentAssets": "other_current_assets",
    "nonCurrentAssetsTotal": "non_current_assets",
    "longTermInvestments": "long_term_investments",
    "propertyPlantAndEquipmentNet": "property_plant_equipment_net",
    "propertyPlantAndEquipmentGross": "property_plant_equipment_gross",
    "accumulatedDepreciation": "accumulated_depreciation",
    "accumulatedAmortization": "accumulated_amortization",
    "goodWill": "goodwill",
    "intangibleAssets": "intangible_assets",
    "otherAssets": "other_assets",
    "deferredLongTermAssetCharges": "deferred_long_term_asset_charges",
    # EODHD's misspelling — kept verbatim on the vendor side, mapped to a
    # correctly-spelled column. The corrected spelling is also accepted
    # so an upstream typo fix doesn't silently zero the column.
    "nonCurrrentAssetsOther": "non_current_assets_other",
    "nonCurrentAssetsOther": "non_current_assets_other",
    "earningAssets": "earning_assets",
    "totalLiab": "total_liabilities",
    "totalCurrentLiabilities": "current_liabilities",
    "accountsPayable": "accounts_payable",
    "currentDeferredRevenue": "current_deferred_revenue",
    "shortTermDebt": "short_term_debt",
    "shortLongTermDebt": "short_long_term_debt",
    "shortLongTermDebtTotal": "short_long_term_debt_total",
    "otherCurrentLiab": "other_current_liabilities",
    "nonCurrentLiabilitiesTotal": "non_current_liabilities",
    "longTermDebt": "long_term_debt",
    "longTermDebtTotal": "long_term_debt_total",
    "capitalLeaseObligations": "capital_lease_obligations",
    "deferredLongTermLiab": "deferred_long_term_liabilities",
    "otherLiab": "other_liabilities",
    "nonCurrentLiabilitiesOther": "non_current_liabilities_other",
    "negativeGoodwill": "negative_goodwill",
    "warrants": "warrants",
    "preferredStockRedeemable": "preferred_stock_redeemable",
    "totalStockholderEquity": "total_stockholder_equity",
    "commonStock": "common_stock",
    "capitalStock": "capital_stock",
    "additionalPaidInCapital": "additional_paid_in_capital",
    "retainedEarnings": "retained_earnings",
    "treasuryStock": "treasury_stock",
    "accumulatedOtherComprehensiveIncome": "accumulated_other_comprehensive_income",
    "otherStockholderEquity": "other_stockholder_equity",
    "commonStockTotalEquity": "common_stock_total_equity",
    "preferredStockTotalEquity": "preferred_stock_total_equity",
    "retainedEarningsTotalEquity": "retained_earnings_total_equity",
    # EODHD's misspelling — kept verbatim on the vendor side. The
    # corrected spelling is also accepted so an upstream typo fix
    # doesn't silently zero the column.
    "capitalSurpluse": "capital_surplus",
    "capitalSurplus": "capital_surplus",
    "totalPermanentEquity": "total_permanent_equity",
    "noncontrollingInterestInConsolidatedEntity": "noncontrolling_interest",
    "temporaryEquityRedeemableNoncontrollingInterests": "temporary_equity_redeemable_noncontrolling",
    "liabilitiesAndStockholdersEquity": "liabilities_and_stockholders_equity",
    "netDebt": "net_debt",
    "netTangibleAssets": "net_tangible_assets",
    "netWorkingCapital": "net_working_capital",
    "investments": "investments",
    "commonStockSharesOutstanding": "common_stock_shares_outstanding",
}
_CASHFLOW_LINE_ITEMS: dict[str, str] = {
    "totalCashFromOperatingActivities": "operating_cash_flow",
    "totalCashflowsFromInvestingActivities": "investing_cash_flow",
    "totalCashFromFinancingActivities": "financing_cash_flow",
    "netIncome": "net_income",
    "depreciation": "depreciation",
    "stockBasedCompensation": "stock_based_compensation",
    "changeInWorkingCapital": "change_in_working_capital",
    "changeToInventory": "change_to_inventory",
    "changeToAccountReceivables": "change_to_account_receivables",
    "changeToLiabilities": "change_to_liabilities",
    "changeToOperatingActivities": "change_to_operating_activities",
    "changeToNetincome": "change_to_net_income",
    "changeReceivables": "change_receivables",
    "cashFlowsOtherOperating": "cash_flows_other_operating",
    "otherNonCashItems": "other_non_cash_items",
    "capitalExpenditures": "capital_expenditures",
    "investments": "investments",
    "otherCashflowsFromInvestingActivities": "other_cash_flows_investing",
    "dividendsPaid": "dividends_paid",
    "netBorrowings": "net_borrowings",
    "issuanceOfCapitalStock": "issuance_of_capital_stock",
    "salePurchaseOfStock": "sale_purchase_of_stock",
    "otherCashflowsFromFinancingActivities": "other_cash_flows_financing",
    "changeInCash": "change_in_cash",
    "cashAndCashEquivalentsChanges": "cash_and_cash_equivalents_changes",
    "beginPeriodCashFlow": "begin_period_cash_flow",
    "endPeriodCashFlow": "end_period_cash_flow",
    "exchangeRateChanges": "exchange_rate_changes",
    "freeCashFlow": "free_cash_flow",
}

# Vendor-string → canonical literal maps (vendor-agnostic principle: the
# lake never sees vendor vocabulary).

# EODHD ESG ``Involvement`` is a closed Yes/No set — lower-case it to match
# the schema's ``Literal["yes", "no"]``. Anything else gets dropped at the
# parse boundary (logged once per ticker).
_INVOLVEMENT_MAP: dict[str, Literal["yes", "no"]] = {
    "yes": "yes",
    "y": "yes",
    "true": "yes",
    "no": "no",
    "n": "no",
    "false": "no",
}

# Owner-relation keyword priority. EODHD's ``ownerRelationship`` is
# free-form text mixing role and rank ("Chief Executive Officer", "Director",
# "Officer, Director", "10% Owner", combined commas, …). We keyword-match
# in priority order so one rule covers all the variants we've seen, then
# combine officer+director into the dual literal. Any non-empty string that
# matches none of these falls back to ``"other"`` so the column stays
# typed; ``None`` means the vendor didn't supply a value at all.
_OWNER_RELATION_TEN_PERCENT = ("10%", "ten percent")
_OWNER_RELATION_DIRECTOR_KW = "director"
_OWNER_RELATION_OFFICER_KW = "officer"


def _normalize_owner_relation(
    raw: Any,
) -> Literal["officer", "director", "officer_and_director", "ten_percent_owner", "other"] | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return None
    if any(needle in text for needle in _OWNER_RELATION_TEN_PERCENT):
        return "ten_percent_owner"
    has_officer = _OWNER_RELATION_OFFICER_KW in text
    has_director = _OWNER_RELATION_DIRECTOR_KW in text
    if has_officer and has_director:
        return "officer_and_director"
    if has_officer:
        return "officer"
    if has_director:
        return "director"
    return "other"


# EODHD's macro ``Period`` strings → canonical lower-case literal. Anything
# outside this set falls through to ``None`` at parse time (and emits one
# ``unknown`` log) so the value still lands in the lake even when the
# cadence tag is unfamiliar.
_MACRO_PERIOD_MAP: dict[str, MacroPeriod] = {
    "annual": "annual",
    "yearly": "annual",
    "quarterly": "quarterly",
    "monthly": "monthly",
}

# Canonical EODHD macro-indicator keys (snake_case). Sourced from
# https://eodhd.com/financial-apis/macroeconomics-data-api — the vendor's
# closed-ish published list. Used for CLI completion + as a reference set;
# the schema itself stays free-text because the vendor is "happy to add
# more by request" so the list is not actually closed.
EODHD_MACRO_INDICATORS: tuple[str, ...] = (
    "real_interest_rate",
    "population_total",
    "population_growth_annual",
    "inflation_consumer_prices_annual",
    "consumer_price_index",
    "gdp_current_usd",
    "gdp_per_capita_usd",
    "gdp_growth_annual",
    "debt_percent_gdp",
    "net_trades_goods_services",
    "inflation_gdp_deflator_annual",
    "agriculture_value_added_percent_gdp",
    "industry_value_added_percent_gdp",
    "services_value_added_percent_gdp",
    "exports_of_goods_services_percent_gdp",
    "imports_of_goods_services_percent_gdp",
    "gross_capital_formation_percent_gdp",
    "net_migration",
    "gni_usd",
    "gni_per_capita_usd",
    "gni_ppp_usd",
    "gni_per_capita_ppp_usd",
    "income_share_lowest_twenty",
    "life_expectancy",
    "fertility_rate",
    "prevalence_hiv_total",
    "co2_emissions_tons_per_capita",
    "surface_area_km",
    "poverty_poverty_lines_percent_population",
    "revenue_excluding_grants_percent_gdp",
    "cash_surplus_deficit_percent_gdp",
    "startup_procedures_register",
    "market_cap_domestic_companies_percent_gdp",
    "mobile_subscriptions_per_hundred",
    "internet_users_per_hundred",
    "high_technology_exports_percent_total",
    "merchandise_trade_percent_gdp",
    "total_debt_service_percent_gni",
    "unemployment_total_percent",
)

# Default indicator the EODHD endpoint falls back to when the caller omits
# ``indicator=`` — kept aligned with the vendor's documented default so a
# pass-through call from us produces the same series the vendor would.
EODHD_DEFAULT_MACRO_INDICATOR = "gdp_current_usd"


def _normalize_macro_indicator(raw: str) -> str:
    """Coerce a macro-indicator label into the canonical lower_snake_case
    form used as the lake's key. Replaces whitespace + punctuation runs
    with single underscores, lowercases, and trims leading/trailing
    underscores. ``Real GDP Total`` → ``real_gdp_total``.
    """
    text = raw.strip().lower()
    if not text:
        return text
    out_chars: list[str] = []
    for ch in text:
        if ch.isalnum():
            out_chars.append(ch)
        else:
            # Collapse runs of non-alnum into a single underscore separator.
            if out_chars and out_chars[-1] != "_":
                out_chars.append("_")
    return "".join(out_chars).strip("_")


def _normalize_macro_period(raw: Any) -> MacroPeriod | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return None
    period = _MACRO_PERIOD_MAP.get(text)
    if period is None:
        _log_unknown_vendor_value("eodhd.normalize.unknown_macro_period", raw)
    return period


_BEFORE_AFTER_MARKET_MAP = {
    "BeforeMarket": "before",
    "AfterMarket": "after",
    "DuringMarket": "during",
}
_PERIOD_RELATIVE_MAP = {
    "-1y": "prior_year",
    "-1q": "prior_quarter",
    "0q": "current_quarter",
    "+1q": "next_quarter",
    "0y": "current_year",
    "+1y": "next_year",
}
# EODHD's `General.Type` strings vary in capitalization; we normalize on
# lower-cased contains-checks. Anything that doesn't match falls into "other".
_SECURITY_TYPE_KEYWORDS = (
    ("preferred", "preferred_stock"),
    ("adr", "adr"),
    ("etf", "etf"),
    ("fund", "fund"),
    ("common", "common_stock"),
)


class EodhdFreeTierError(DataSourceError):
    """Raised when the API signals an endpoint is blocked on the free tier."""


class EodhdQuotaExceededError(QuotaExceededError):
    """HTTP 402: the account used its daily allowance. Requests fail until
    the vendor's counter resets at midnight UTC, so retrying is pointless."""


#: What each endpoint costs in EODHD API calls, by path prefix, measured on
#: an All-in-one account (docs/backfill.md). Anything else costs one. On
#: 2026-10-12 index members (``/fundamentals/{CODE}.INDX``) cost 10 like any
#: ``/fundamentals`` call, while ``/exchange-details``, ``/ust/*``, the IPO
#: and split calendars and each ``/id-mapping`` page cost one. The costs are
#: settings (``[sources.eodhd.call_costs]``, REQ-DATA-PERF-4).
_DEFAULT_COSTS = EodhdCallCosts()


def request_cost(path: str, costs: EodhdCallCosts | None = None) -> int:
    """API calls one request to ``path`` (the part after ``/api``) costs."""
    return (costs or _DEFAULT_COSTS).cost(path)


class EodhdErrorAnswer(DataSourceError):
    """A JSON object that only carries an error, sent with status 200. The
    parsers look for rows and would read it as "no data"."""


class EodhdAllEndpointsFailedError(DataSourceError):
    """Raised when every parallel sub-fetch in ``fetch_metadata`` failed
    with a transport-class error (network, HTTP, JSON decode). Free-tier
    blocks do **not** trigger this — they're a legitimate steady state for
    free-tier users and produce empty bundles instead. The pipeline's
    per-ticker soft-fail catches this so the run continues with the
    failed ticker recorded in ``tickers_failed``."""


class EodhdUnreachableError(EodhdAllEndpointsFailedError, SourceUnavailableError):
    """Every endpoint failed because EODHD did not answer, so the failure
    says nothing about the ticker."""


class EodhdFieldParseError(DataSourceError):
    """Raised when a vendor field fails Pydantic validation on the way
    into one of our row schemas (e.g. ``CouponRate=\"approx 4%\"``,
    ``CirculatingSupply=-1``). Wraps the ``ValidationError`` with vendor
    + ticker context so the operator-facing log line names the data
    quality issue, not the schema constraint."""


# ---- pure parsers (unit-tested) --------------------------------------------


#: Fields every EOD price answer carries. When every row lacks one, the
#: vendor changed its schema (REQ-DATA-SRC-12).
_PRICE_EXPECTED_FIELDS = ("date", "close")


#: What a tick answer must carry: time (ms), price, shares and the order of
#: the day.
_TICK_FIELDS = ("ts", "price", "shares", "seq")


def parse_ticks_response(ticker: str, payload: Any) -> pd.DataFrame:
    """``/ticks`` as a frame of ``timestamp`` (naive UTC), ``price``,
    ``size`` and ``seq``. The vendor sends one array per field. A row with no
    price or no size is no trade and is left out."""
    _check_free_tier(payload)
    if payload == [] or payload == {}:
        payload = {name: [] for name in _TICK_FIELDS}
    if not isinstance(payload, dict):
        raise DataSourceError(f"unexpected tick answer for {ticker}: {type(payload).__name__}")
    missing = tuple(name for name in _TICK_FIELDS if name not in payload)
    if missing:
        raise SchemaDriftError(
            f"the tick answer for {ticker} has no {', '.join(missing)}", fields=missing
        )
    lengths = {len(payload[name]) for name in _TICK_FIELDS}
    if len(lengths) != 1:
        raise DataSourceError(f"the tick answer for {ticker} has arrays of different lengths")
    raw = pd.DataFrame(
        {
            name: pd.to_numeric(pd.Series(payload[name], dtype=object), errors="coerce")
            for name in _TICK_FIELDS
        }
    )
    sound = raw["ts"].notna() & (raw["price"] > 0) & (raw["shares"] > 0)
    dropped = len(raw) - int(np.count_nonzero(sound))
    if dropped:
        _PARSER_LOG.info("eodhd.ticks.rows_dropped", ticker=ticker, dropped=dropped, of=len(raw))
    raw = raw.loc[sound].reset_index(drop=True)
    trades = pd.DataFrame(
        {
            "timestamp": pd.to_datetime(raw["ts"].astype("int64"), unit="ms").astype(
                "datetime64[us]"
            ),
            "price": raw["price"].astype(float),
            "size": raw["shares"].astype(float),
            "seq": raw["seq"].fillna(0).astype("int64"),
        }
    )
    return trades.sort_values(["timestamp", "seq"], kind="stable", ignore_index=True)


def parse_prices_response(ticker: str, payload: Any) -> Iterator[RawPriceBar]:
    """Parse ``/api/eod/{TICKER}``. The volume is still the vendor's, in the
    shares of after every split (``split_adjusted``)."""
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return iter(())
    rows = [r for r in payload if isinstance(r, dict)]
    for row in rows:
        if _FREE_TIER_WARNING_KEY in row and "date" not in row:
            raise EodhdFreeTierError(str(row.get(_FREE_TIER_WARNING_KEY)))
    lost = tuple(f for f in _PRICE_EXPECTED_FIELDS if rows and all(f not in r for r in rows))
    if lost:
        raise SchemaDriftError(
            f"eodhd prices for {ticker} have no {', '.join(repr(f) for f in lost)}",
            fields=lost,
        )
    for row in rows:
        if "date" not in row:
            continue
        # a null or missing price is kept as None: the quality checker
        # quarantines that row instead of the whole ticker failing
        yield RawPriceBar(
            ticker=ticker,
            date=row["date"],
            open=row.get("open"),
            high=row.get("high"),
            low=row.get("low"),
            close=row.get("close"),
            adj_close=_adjusted(row),
            volume=row.get("volume"),
            volume_basis="split_adjusted",
        )


def parse_fx_response(base: str, quote: str, payload: Any) -> list[FxRateRow]:
    """Parse ``/api/eod/{BASE}{QUOTE}.FOREX`` into :class:`FxRateRow` rows:
    the close is the rate (quote units per one base). Rows without a date
    or a positive close are dropped."""
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return []
    out: list[FxRateRow] = []
    for row in payload:
        if not isinstance(row, dict) or "date" not in row:
            continue
        close = row.get("close")
        try:
            rate = float(close) if close is not None else 0.0
        except (TypeError, ValueError):
            continue
        if rate <= 0:
            continue
        try:
            out.append(
                FxRateRow(
                    base_currency=base,
                    quote_currency=quote,
                    observation_date=row["date"],
                    rate=rate,
                    source="eodhd",
                )
            )
        except ValueError:
            continue
    return out


def _adjusted(row: dict) -> Any:
    """The vendor's adjusted close, or the close when it sent none."""
    adj = row.get("adjusted_close")
    return row.get("close") if adj is None else adj


def parse_bulk_eod_response(exchange: str, payload: Any) -> list[RawPriceBar]:
    """Parse ``/api/eod-bulk-last-day/{exchange}`` (one row per symbol for
    one day) into :class:`RawPriceBar` rows keyed ``CODE.EXCHANGE``, with
    the vendor's ``split_adjusted`` volume. Malformed rows are dropped and
    counted."""
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return []
    out: list[RawPriceBar] = []
    dropped = 0
    for row in payload:
        if not isinstance(row, dict) or "code" not in row:
            dropped += 1
            continue
        try:
            out.append(
                RawPriceBar(
                    ticker=f"{row['code']}.{exchange}",
                    date=row["date"],
                    open=row.get("open"),
                    high=row.get("high"),
                    low=row.get("low"),
                    close=row.get("close"),
                    adj_close=_adjusted(row),
                    volume=row.get("volume"),
                    volume_basis="split_adjusted",
                )
            )
        except (KeyError, TypeError, ValidationError):
            dropped += 1
    _log_parse_drops("bulk_eod", exchange, len(out), dropped)
    return out


def _parse_symbol_row(row: dict, exchange: str, delisted: bool) -> SymbolListing | None:
    ticker = f"{row['Code']}.{exchange}"
    asset_class = classify_asset_class(ticker)
    try:
        return SymbolListing(
            ticker=ticker,
            exchange=row.get("Exchange") or None,
            name=row.get("Name") or None,
            currency=row.get("Currency") or None,
            country=row.get("Country") or None,
            asset_class=asset_class,
            security_type=(
                _normalize_security_type(row.get("Type")) if asset_class == "equity" else None
            ),
            isin=row.get("Isin") or None,
            is_delisted=delisted,
        )
    except ValidationError:
        return None


def parse_intraday_response(ticker: str, payload: Any) -> Iterator[IntradayBar]:
    """Parse ``/api/intraday/{ticker}`` into IntradayBar entries.

    Each row has a Unix ``timestamp`` (seconds since epoch); we convert to
    a UTC ``datetime``. Volume can legitimately be ``None`` for post-market
    bars on thin names.
    """
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return
    kept = 0
    dropped = 0
    try:
        for row in payload:
            if not isinstance(row, dict):
                dropped += 1
                continue
            ts = row.get("timestamp")
            if ts is None:
                dropped += 1
                continue
            try:
                ts_int = int(ts)
            except (TypeError, ValueError):
                dropped += 1
                continue
            when = datetime.fromtimestamp(ts_int, tz=UTC)
            close_val = row.get("close")
            if close_val is None:
                dropped += 1
                continue
            kept += 1
            yield IntradayBar(
                ticker=ticker,
                timestamp=when,
                open=row.get("open", close_val),
                high=row.get("high", close_val),
                low=row.get("low", close_val),
                close=close_val,
                adj_close=close_val,
                volume=row.get("volume"),
            )
    finally:
        _log_parse_drops("parse_intraday_response", ticker, kept, dropped)


def parse_financial_statements_response(ticker: str, payload: Any) -> FinancialStatementsBundle:
    """Parse the EODHD ``/fundamentals`` payload into the three statement
    streams.

    EODHD returns all three financial statements under one ``Financials``
    key; we project each section into its statement-specific row type so
    downstream code never has to know vendor camelCase names.
    """
    _check_free_tier(payload)
    if not isinstance(payload, dict):
        return FinancialStatementsBundle()
    financials = payload.get("Financials") or {}
    return FinancialStatementsBundle(
        income=tuple(
            _iter_statement_section(
                ticker,
                financials.get("Income_Statement") or {},
                _INCOME_LINE_ITEMS,
                IncomeStatementRow,
            )
        ),
        balance=tuple(
            _iter_statement_section(
                ticker,
                financials.get("Balance_Sheet") or {},
                _BALANCE_LINE_ITEMS,
                BalanceSheetRow,
            )
        ),
        cashflow=tuple(
            _iter_statement_section(
                ticker,
                financials.get("Cash_Flow") or {},
                _CASHFLOW_LINE_ITEMS,
                CashFlowStatementRow,
            )
        ),
    )


def _iter_statement_section(
    ticker: str,
    section: dict,
    line_item_map: dict[str, str],
    row_cls: type,
) -> Iterator[Any]:
    """Yield ``row_cls`` instances from one statement section.

    ``section`` is the vendor object under ``Financials.<Statement_Name>``;
    inside it sit ``quarterly`` and ``yearly`` sub-objects keyed by
    period date strings. We project each period dict into one wide row
    by translating known camelCase keys via ``line_item_map`` and dropping
    everything else.

    Unknown frequency sub-keys (e.g. a future ``ttm`` block) are logged
    once at info-level so a vendor extension doesn't silently leak
    data; malformed period entries are counted and reported via the
    shared ``_log_parse_drops`` channel so silent corruption surfaces
    in observability.
    """
    statement_label = row_cls.__name__
    if isinstance(section, dict):
        for sub_key in section:
            if sub_key not in _FREQUENCY_MAP and sub_key != "currency_symbol":
                _log_unknown_vendor_value(
                    "eodhd.statement.unknown_frequency",
                    {"statement": statement_label, "ticker": ticker, "key": sub_key},
                )
    kept = 0
    dropped = 0
    try:
        for vendor_freq, canonical_freq in _FREQUENCY_MAP.items():
            periods = section.get(vendor_freq) or {}
            if not isinstance(periods, dict):
                continue
            for period_key, period_dict in periods.items():
                if not isinstance(period_dict, dict):
                    dropped += 1
                    continue
                period_end = _parse_date(period_dict.get("date") or period_key)
                if period_end is None:
                    dropped += 1
                    continue
                kwargs: dict[str, Any] = {
                    "ticker": ticker,
                    "period_end": period_end,
                    "frequency": canonical_freq,
                    "filing_date": _parse_date(period_dict.get("filing_date")),
                    "currency": period_dict.get("currency_symbol"),
                }
                # ``vendor_key in period_dict`` collapses "absent" and
                # "explicit null" to the same write-NULL semantic. The
                # lake's statement upsert uses COALESCE(EXCLUDED, table)
                # in the UPDATE clause so NULL doesn't overwrite a prior
                # non-NULL value — but it also means a vendor explicitly
                # restating a line to NULL is a no-op on update. That's
                # the right trade-off here (vendor flake > silent wipe).
                for vendor_key, canonical_key in line_item_map.items():
                    if vendor_key in period_dict:
                        kwargs[canonical_key] = _coerce_optional_float(period_dict[vendor_key])
                kept += 1
                yield row_cls(**kwargs)
    finally:
        _log_parse_drops(f"_iter_statement_section[{statement_label}]", ticker, kept, dropped)


def _check_free_tier(payload: Any) -> None:
    if isinstance(payload, str):
        lowered = payload.lower()
        if any(marker in lowered for marker in _FREE_TIER_MARKERS):
            raise EodhdFreeTierError(payload.strip())


# Pure parsers don't have a bound source-instance logger, so they share a
# module-level structlog logger for emitting drop-rate observability when
# they have to skip malformed vendor rows.
_PARSER_LOG = get_logger("stonks.ingest.sources.eodhd.parsers")


def _log_unknown_vendor_value(event: str, raw: Any) -> None:
    """Emit a single info-level event when a normalizer encounters a
    vendor string outside its known keyword set. Distinct from "vendor
    said nothing" (the field is empty / non-string) — this is "vendor
    said *something* and we couldn't classify it", which is the signal
    we extend the keyword table from.
    """
    _PARSER_LOG.info(event, raw=raw)


# Threshold above which a "we dropped some rows" event is loud (WARN
# = canary for vendor schema break) rather than quiet (DEBUG).
_HIGH_DROP_RATIO = 0.5


def _log_parse_drops(parser: str, ticker: str, kept: int, dropped: int) -> None:
    """Emit a structured log line summarizing how many rows a parser had to
    skip. Quiet at DEBUG for the occasional bad row; LOUD at WARN when the
    drop ratio crosses ``_HIGH_DROP_RATIO`` (a strong signal that the vendor
    changed its response shape and we're silently losing data)."""
    if dropped == 0:
        return
    total = kept + dropped
    drop_rate = dropped / total if total > 0 else 0.0
    if drop_rate >= _HIGH_DROP_RATIO:
        _PARSER_LOG.warning(
            "eodhd.parser.high_drop_rate",
            parser=parser,
            ticker=ticker,
            kept=kept,
            dropped=dropped,
            drop_rate=round(drop_rate, 3),
        )
    else:
        _PARSER_LOG.debug(
            "eodhd.parser.drops",
            parser=parser,
            ticker=ticker,
            kept=kept,
            dropped=dropped,
        )


class _SideRows[Row: BaseModel]:
    """Builds the rows of one side list of a company. A row the schema
    refuses is dropped and counted (:func:`_log_parse_drops`), so one odd
    value never costs the company its other data. Statements stay strict."""

    def __init__(self, row_class: type[Row], ticker: str, parser: str | None = None) -> None:
        self._class = row_class
        self._parser = parser or row_class.__name__
        self._ticker = ticker
        self._kept = 0
        self._dropped = 0

    def row(self, **values: Any) -> Row | None:
        try:
            row = self._class(ticker=self._ticker, **values)
        except ValidationError:
            return self.drop()
        self._kept += 1
        return row

    def drop(self) -> None:
        self._dropped += 1

    def log(self) -> None:
        _log_parse_drops(self._parser, self._ticker, self._kept, self._dropped)


def _side_row[Row: BaseModel](row_class: type[Row], ticker: str, **values: Any) -> Row | None:
    """A side row a company has one of (``None``: the schema refuses it)."""
    rows = _SideRows(row_class, ticker)
    row = rows.row(**values)
    rows.log()
    return row


def _profile_row(ticker: str, **values: Any) -> TickerProfile:
    """The profile without the values the schema refuses. They are logged and
    left empty, so what is stored for them stays."""
    try:
        return TickerProfile(id=ticker, **values)
    except ValidationError as exc:
        odd = {str(e["loc"][0]) for e in exc.errors() if e.get("loc")}
        _PARSER_LOG.warning("eodhd.profile.odd_values", ticker=ticker, fields=sorted(odd))
        return TickerProfile(id=ticker, **{k: v for k, v in values.items() if k not in odd})


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _coerce_optional_float(value: Any) -> float | None:
    if value is None or value == "None" or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _coerce_optional_int(value: Any) -> int | None:
    v = _coerce_optional_float(value)
    return int(v) if v is not None else None


def _coerce_optional_bool(value: Any) -> bool | None:
    """``None`` when the vendor gives no flag, which is not a no."""
    if isinstance(value, bool | int):
        return bool(value)
    return {"true": True, "1": True, "false": False, "0": False}.get(str(value).strip().lower())


def _str_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str) and item)


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        # EODHD's news feed sometimes returns "YYYY-MM-DD HH:MM:SS" with no
        # offset. We assume UTC in that case so downstream code never has to
        # juggle naive timestamps.
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return None


def _normalize_security_type(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    needle = raw.strip().lower()
    for keyword, canonical in _SECURITY_TYPE_KEYWORDS:
        if keyword in needle:
            return canonical
    return "other"


# ---- extended-fundamentals parsers (pure, unit-tested) ---------------------


def parse_profile_from_fundamentals(ticker: str, payload: Any) -> TickerProfile | None:
    """Extract the static :class:`TickerProfile` from the fundamentals JSON.

    Volatile metrics (beta, short interest, ownership %) are routed to
    :class:`TickerSnapshotRow` via :func:`parse_ticker_snapshot_from_fundamentals`.
    """
    if not isinstance(payload, dict):
        return None
    general = payload.get("General") or {}
    address_data = general.get("AddressData") or {}

    return _profile_row(
        ticker,
        exchange=general.get("Exchange"),
        currency=general.get("CurrencyCode"),
        name=general.get("Name"),
        country_iso=general.get("CountryISO"),
        sector=general.get("Sector"),
        industry=general.get("Industry"),
        gic_sector=general.get("GicSector"),
        gic_group=general.get("GicGroup"),
        gic_industry=general.get("GicIndustry"),
        gic_sub_industry=general.get("GicSubIndustry"),
        ipo_date=_parse_date(general.get("IPODate")),
        is_delisted=_coerce_optional_bool(general.get("IsDelisted")),
        delisted_date=_parse_date(general.get("DelistedDate")),
        is_bank=_coerce_optional_bool(general.get("IsBank")),
        fiscal_year_end=general.get("FiscalYearEnd"),
        security_type=_normalize_security_type(general.get("Type")),
        cusip=general.get("CUSIP"),
        cik=general.get("CIK"),
        isin=general.get("ISIN"),
        open_figi=general.get("OpenFigi"),
        lei=general.get("LEI"),
        employer_id_number=general.get("EmployerIdNumber"),
        primary_ticker=general.get("PrimaryTicker"),
        address_street=address_data.get("Street"),
        address_city=address_data.get("City"),
        address_state=address_data.get("State"),
        address_country=address_data.get("Country"),
        address_zip=address_data.get("ZIP"),
        phone=general.get("Phone"),
        web_url=general.get("WebURL"),
        description=general.get("Description"),
        updated_at=_parse_datetime(general.get("UpdatedAt")),
    )


def parse_ticker_snapshot_from_fundamentals(
    ticker: str, payload: Any, as_of: date | None = None
) -> TickerSnapshotRow | None:
    """Extract the volatile per-ticker metrics into a snapshot row.

    Vendors don't always carry an explicit "as of" date for these fields;
    callers can override via ``as_of``, otherwise we use today's date so
    the row has a valid time-series anchor.
    """
    if not isinstance(payload, dict):
        return None
    shares_stats = payload.get("SharesStats") or {}
    technicals = payload.get("Technicals") or {}

    snapshot_date = as_of or utc_today(SYSTEM_CLOCK)
    beta = _coerce_optional_float(technicals.get("Beta"))
    short_percent = _coerce_optional_float(
        shares_stats.get("ShortPercentFloat")
        or shares_stats.get("ShortPercent")
        or technicals.get("ShortPercent")
    )
    percent_insiders = _coerce_optional_float(shares_stats.get("PercentInsiders"))
    percent_institutions = _coerce_optional_float(shares_stats.get("PercentInstitutions"))

    if all(v is None for v in (beta, short_percent, percent_insiders, percent_institutions)):
        return None

    return _side_row(
        TickerSnapshotRow,
        ticker,
        snapshot_date=snapshot_date,
        beta=beta,
        short_percent=short_percent,
        percent_insiders=percent_insiders,
        percent_institutions=percent_institutions,
    )


def parse_earnings_announcements_from_fundamentals(
    ticker: str, payload: Any
) -> Iterator[EarningsAnnouncementRow]:
    """Parse ``Earnings.History`` into structured earnings events.

    Replaces the older flat ``AnalystEstimateRow(metric, value)`` shape: the
    structured form preserves the announcement timing (``report_date`` /
    ``before_after_market``) and pairs actual + estimate + surprise on the
    same row.
    """
    if not isinstance(payload, dict):
        return iter(())
    history = ((payload.get("Earnings") or {}).get("History")) or {}
    return _iter_earnings_announcements(ticker, history)


def _iter_earnings_announcements(ticker: str, history: dict) -> Iterator[EarningsAnnouncementRow]:
    side = _SideRows(EarningsAnnouncementRow, ticker)
    for period_key, row in history.items():
        if not isinstance(row, dict):
            continue
        period_end = _parse_date(row.get("date") or period_key)
        if period_end is None:
            continue
        built = side.row(
            period_end=period_end,
            report_date=_parse_date(row.get("reportDate")),
            before_after_market=_BEFORE_AFTER_MARKET_MAP.get(row.get("beforeAfterMarket") or ""),
            currency=row.get("currency"),
            eps_actual=_coerce_optional_float(row.get("epsActual")),
            eps_estimate=_coerce_optional_float(row.get("epsEstimate")),
            eps_difference=_coerce_optional_float(row.get("epsDifference")),
            surprise_percent=_coerce_optional_float(row.get("surprisePercent")),
        )
        if built is not None:
            yield built
    side.log()


def parse_analyst_forecasts_from_fundamentals(
    ticker: str, payload: Any
) -> Iterator[AnalystForecastRow]:
    """Parse ``Earnings.Trend`` into analyst dispersion + revision rows.

    Vendor strings ``-1q`` / ``0q`` / ``+1q`` / ``-1y`` / ``0y`` / ``+1y``
    map to the canonical ``period_relative`` literal.
    """
    if not isinstance(payload, dict):
        return iter(())
    trend = ((payload.get("Earnings") or {}).get("Trend")) or {}
    return _iter_analyst_forecasts(ticker, trend)


def _iter_analyst_forecasts(ticker: str, trend: dict) -> Iterator[AnalystForecastRow]:
    side = _SideRows(AnalystForecastRow, ticker)
    for period_key, row in trend.items():
        if not isinstance(row, dict):
            continue
        period_end = _parse_date(row.get("date") or period_key)
        if period_end is None:
            continue
        period_relative = _PERIOD_RELATIVE_MAP.get(row.get("period") or "")
        if period_relative is None:
            # part of the row's key: without it the row cannot be stored
            _log_unknown_vendor_value("eodhd.forecasts.unknown_period", row.get("period"))
            side.drop()
            continue
        built = side.row(
            period_end=period_end,
            period_relative=period_relative,
            growth=_coerce_optional_float(row.get("growth")),
            eps_estimate_avg=_coerce_optional_float(row.get("earningsEstimateAvg")),
            eps_estimate_low=_coerce_optional_float(row.get("earningsEstimateLow")),
            eps_estimate_high=_coerce_optional_float(row.get("earningsEstimateHigh")),
            eps_estimate_year_ago=_coerce_optional_float(row.get("earningsEstimateYearAgoEps")),
            eps_estimate_n_analysts=_coerce_optional_int(
                row.get("earningsEstimateNumberOfAnalysts")
            ),
            eps_estimate_growth=_coerce_optional_float(row.get("earningsEstimateGrowth")),
            revenue_estimate_avg=_coerce_optional_float(row.get("revenueEstimateAvg")),
            revenue_estimate_low=_coerce_optional_float(row.get("revenueEstimateLow")),
            revenue_estimate_high=_coerce_optional_float(row.get("revenueEstimateHigh")),
            revenue_estimate_year_ago=_coerce_optional_float(row.get("revenueEstimateYearAgoEps")),
            revenue_estimate_n_analysts=_coerce_optional_int(
                row.get("revenueEstimateNumberOfAnalysts")
            ),
            revenue_estimate_growth=_coerce_optional_float(row.get("revenueEstimateGrowth")),
            eps_trend_current=_coerce_optional_float(row.get("epsTrendCurrent")),
            eps_trend_7d_ago=_coerce_optional_float(row.get("epsTrend7daysAgo")),
            eps_trend_30d_ago=_coerce_optional_float(row.get("epsTrend30daysAgo")),
            eps_trend_60d_ago=_coerce_optional_float(row.get("epsTrend60daysAgo")),
            eps_trend_90d_ago=_coerce_optional_float(row.get("epsTrend90daysAgo")),
            eps_revisions_up_7d=_coerce_optional_int(row.get("epsRevisionsUpLast7days")),
            eps_revisions_up_30d=_coerce_optional_int(row.get("epsRevisionsUpLast30days")),
            eps_revisions_down_7d=_coerce_optional_int(row.get("epsRevisionsDownLast7days")),
            eps_revisions_down_30d=_coerce_optional_int(row.get("epsRevisionsDownLast30days")),
        )
        if built is not None:
            yield built
    side.log()


def parse_analyst_ratings_from_fundamentals(
    ticker: str, payload: Any, as_of: date | None = None
) -> AnalystRatingsRow | None:
    """Extract the consensus ratings snapshot.

    The row carries an explicit ``snapshot_date`` so the table is a proper
    time series; callers pass ``as_of`` (or we fall back to today) since
    EODHD doesn't expose a per-snapshot timestamp on this object.
    """
    if not isinstance(payload, dict):
        return None
    ratings = payload.get("AnalystRatings")
    if not isinstance(ratings, dict):
        return None
    return _side_row(
        AnalystRatingsRow,
        ticker,
        snapshot_date=as_of or utc_today(SYSTEM_CLOCK),
        target_price=_coerce_optional_float(ratings.get("TargetPrice")),
        strong_buy=_coerce_optional_int(ratings.get("StrongBuy")) or 0,
        buy=_coerce_optional_int(ratings.get("Buy")) or 0,
        hold=_coerce_optional_int(ratings.get("Hold")) or 0,
        sell=_coerce_optional_int(ratings.get("Sell")) or 0,
        strong_sell=_coerce_optional_int(ratings.get("StrongSell")) or 0,
    )


def parse_holders_from_fundamentals(ticker: str, payload: Any) -> Iterator[InstitutionalHolderRow]:
    """Parse ``Holders.Institutions`` and ``Holders.Funds`` into rows.

    Both sub-objects share the same shape; the ``holder_kind``
    discriminator distinguishes them downstream.
    """
    if not isinstance(payload, dict):
        return iter(())
    holders = payload.get("Holders")
    if not isinstance(holders, dict):
        return iter(())
    return _iter_holders(ticker, holders)


def _iter_holders(ticker: str, holders: dict) -> Iterator[InstitutionalHolderRow]:
    side = _SideRows(InstitutionalHolderRow, ticker)
    for vendor_kind, canonical_kind in (("Institutions", "institution"), ("Funds", "fund")):
        bucket = holders.get(vendor_kind)
        if not isinstance(bucket, dict):
            continue
        for entry in bucket.values():
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            snapshot_date = _parse_date(entry.get("date"))
            if not name or snapshot_date is None:
                continue
            row = side.row(
                holder_kind=canonical_kind,  # type: ignore[arg-type]
                name=name,
                snapshot_date=snapshot_date,
                total_shares_pct=_coerce_optional_float(entry.get("totalShares")),
                total_assets_pct=_coerce_optional_float(entry.get("totalAssets")),
                current_shares=_coerce_optional_int(entry.get("currentShares")),
                change_shares=_coerce_optional_int(entry.get("change")),
                change_pct=_coerce_optional_float(entry.get("change_p")),
            )
            if row is not None:
                yield row
    side.log()


def parse_esg_from_fundamentals(
    ticker: str, payload: Any
) -> tuple[EsgSnapshotRow | None, list[EsgActivityRow]]:
    """Parse ``ESGScores`` into a header row plus per-activity child rows."""
    if not isinstance(payload, dict):
        return (None, [])
    esg = payload.get("ESGScores")
    if not isinstance(esg, dict):
        return (None, [])
    rating_date = _parse_date(esg.get("RatingDate"))
    if rating_date is None:
        return (None, [])
    snapshot = _side_row(
        EsgSnapshotRow,
        ticker,
        rating_date=rating_date,
        total_esg=_coerce_optional_float(esg.get("TotalEsg") or esg.get("TotalESG")),
        total_esg_percentile=_coerce_optional_float(esg.get("TotalEsgPercentile")),
        environment_score=_coerce_optional_float(esg.get("EnvironmentScore")),
        environment_percentile=_coerce_optional_float(esg.get("EnvironmentScorePercentile")),
        social_score=_coerce_optional_float(esg.get("SocialScore")),
        social_percentile=_coerce_optional_float(esg.get("SocialScorePercentile")),
        governance_score=_coerce_optional_float(esg.get("GovernanceScore")),
        governance_percentile=_coerce_optional_float(esg.get("GovernanceScorePercentile")),
        controversy_level=_coerce_optional_int(esg.get("ControversyLevel")),
    )
    activities_raw = esg.get("ActivitiesInvolvement")
    activities: list[EsgActivityRow] = []
    side = _SideRows(EsgActivityRow, ticker)
    if isinstance(activities_raw, dict):
        for entry in activities_raw.values():
            if not isinstance(entry, dict):
                continue
            activity = entry.get("Activity")
            involvement_raw = entry.get("Involvement")
            if not activity or involvement_raw is None:
                continue
            canonical_involvement = _INVOLVEMENT_MAP.get(str(involvement_raw).strip().lower())
            if canonical_involvement is None:
                # Unknown vendor value (e.g. "Maybe", localized text). Drop
                # the row rather than store an unnormalized string — keeps
                # the schema's Literal["yes","no"] honest.
                continue
            row = side.row(
                rating_date=rating_date,
                activity=str(activity),
                involvement=canonical_involvement,
            )
            if row is not None:
                activities.append(row)
    side.log()
    return (snapshot, activities)


def parse_cross_listings_from_fundamentals(ticker: str, payload: Any) -> Iterator[CrossListingRow]:
    """Parse ``General.Listings`` (other-exchange listings) into rows."""
    if not isinstance(payload, dict):
        return iter(())
    listings = (payload.get("General") or {}).get("Listings")
    if not isinstance(listings, dict):
        return iter(())
    side = _SideRows(CrossListingRow, ticker)
    for entry in listings.values():
        if not isinstance(entry, dict):
            continue
        exchange = entry.get("Exchange")
        code = entry.get("Code")
        if not exchange or not code:
            continue
        row = side.row(
            exchange=exchange,
            exchange_code=code,
            name=entry.get("Name"),
        )
        if row is not None:
            yield row
    side.log()


def parse_officers_from_fundamentals(ticker: str, payload: Any) -> Iterator[OfficerRow]:
    """Parse the current officer roster from ``General.Officers``."""
    if not isinstance(payload, dict):
        return iter(())
    officers = (payload.get("General") or {}).get("Officers")
    if not isinstance(officers, dict):
        return iter(())
    side = _SideRows(OfficerRow, ticker)
    for entry in officers.values():
        if not isinstance(entry, dict):
            continue
        name = entry.get("Name")
        if not name:
            continue
        row = side.row(
            name=name,
            title=entry.get("Title"),
            year_born=_coerce_optional_int(entry.get("YearBorn")),
        )
        if row is not None:
            yield row
    side.log()


def _country_code(raw: Any) -> str | None:
    """A fund holding's country as ISO 3166-1 alpha-2. An unknown name is
    logged and left empty, never stored raw."""
    code = country_code(raw)
    if code is None and isinstance(raw, str) and raw.strip():
        _log_unknown_vendor_value("eodhd.fund_holdings.unknown_country", raw)
    return code


def parse_fund_holdings_from_fundamentals(
    fund: str, payload: Any, *, today: date | None = None
) -> list[FundHoldingRow]:
    """The ``ETF_Data.Holdings`` block of an EODHD ``/fundamentals`` payload
    as :class:`FundHoldingRow` (roadmap 23.14). ``Assets_%`` becomes a
    fraction, ``Country`` an ISO alpha-2 code. The list is dated
    ``General.UpdatedAt`` but never after ``today``. A stock (no
    ``ETF_Data``) or a text error returns no rows. Rows without a positive
    weight, or with a value the schema refuses, are dropped."""
    today = today or datetime.now(UTC).date()
    if not isinstance(payload, dict):
        return []
    etf = payload.get("ETF_Data")
    holdings = etf.get("Holdings") if isinstance(etf, dict) else None
    if not isinstance(holdings, dict):
        return []
    general = payload.get("General") if isinstance(payload.get("General"), dict) else {}
    stated = _parse_date(str(general.get("UpdatedAt") or "")[:10]) if general else None
    as_of = min(stated, today) if stated else today
    rows: list[FundHoldingRow] = []
    dropped = 0
    for key, item in holdings.items():
        if not isinstance(item, dict):
            dropped += 1
            continue
        pct = _coerce_optional_float(item.get("Assets_%"))
        if pct is None or pct <= 0:
            dropped += 1
            continue
        try:
            rows.append(
                FundHoldingRow(
                    fund=fund,
                    holding=str(key),
                    as_of=as_of,
                    weight=pct / 100.0,
                    name=item.get("Name") or None,
                    sector=item.get("Sector") or None,
                    country=_country_code(item.get("Country")),
                    source=EodhdDataSource.source_id,
                )
            )
        except ValidationError:
            dropped += 1
    _log_parse_drops("parse_fund_holdings_from_fundamentals", fund, len(rows), dropped)
    return rows


def parse_shares_outstanding_history(ticker: str, payload: Any) -> Iterator[SharesOutstandingRow]:
    """Fundamentals has an ``outstandingShares`` section with both
    ``annual`` and ``quarterly`` dicts — each period dict carries
    ``dateFormatted`` (ISO date) and ``shares`` (integer count). We pull
    the full history from both, merged, and emit at most one row per
    ``(ticker, date)``. A fiscal-year-end date usually appears in both
    series; when it does the quarterly value wins. Deduping here matters:
    an upsert batch holding the same key twice fails as a whole in DuckDB
    (ON CONFLICT cannot resolve a key twice in one statement).
    """
    if not isinstance(payload, dict):
        return iter(())
    shares_blob = payload.get("outstandingShares")
    if not isinstance(shares_blob, dict):
        return iter(())
    return _iter_shares_outstanding(ticker, shares_blob)


def _iter_shares_outstanding(ticker: str, shares_blob: dict) -> Iterator[SharesOutstandingRow]:
    # Keyed by date: annual is read first so a quarterly entry for the same
    # date overwrites it (quarterly is the finer-grained, fresher series).
    by_date: dict[date, SharesOutstandingRow] = {}
    side = _SideRows(SharesOutstandingRow, ticker)
    for frequency_key in ("annual", "quarterly"):
        periods = shares_blob.get(frequency_key) or {}
        if not isinstance(periods, dict):
            continue
        for period_entry in periods.values():
            if not isinstance(period_entry, dict):
                continue
            d = _parse_date(period_entry.get("dateFormatted") or period_entry.get("date"))
            shares = _coerce_optional_float(period_entry.get("shares"))
            if d is None or shares is None or shares < 0:
                continue
            row = side.row(date=d, shares=shares)
            if row is not None:
                by_date[d] = row
    side.log()
    return iter(by_date.values())


def parse_employee_count_snapshot(
    ticker: str, payload: Any, as_of: date | None = None
) -> EmployeeCountRow | None:
    if not isinstance(payload, dict):
        return None
    count = _coerce_optional_int((payload.get("General") or {}).get("FullTimeEmployees"))
    if count is None:
        return None
    day = as_of or utc_today(SYSTEM_CLOCK)
    return _side_row(EmployeeCountRow, ticker, date=day, count=count)


def parse_dividends_response(ticker: str, payload: Any) -> Iterator[DividendRow]:
    """Parse /api/div/<ticker> into DividendRow entries."""
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return
    kept = 0
    dropped = 0
    try:
        for row in payload:
            if not isinstance(row, dict):
                dropped += 1
                continue
            ex_date = _parse_date(row.get("date"))
            # ``value`` is restated for splits after the ex-date; the domain
            # ``amount`` is the cash actually paid per share on the ex-date
            # (``unadjustedValue``). Older payloads without it fall back.
            amount = _coerce_optional_float(row.get("unadjustedValue"))
            if amount is None:
                amount = _coerce_optional_float(row.get("value"))
            if ex_date is None or amount is None or amount < 0:
                dropped += 1
                continue
            kept += 1
            yield DividendRow(
                ticker=ticker,
                ex_date=ex_date,
                amount=amount,
                currency=row.get("currency"),
                pay_date=_parse_date(row.get("paymentDate")),
                record_date=_parse_date(row.get("recordDate")),
                declaration_date=_parse_date(row.get("declarationDate")),
            )
    finally:
        _log_parse_drops("parse_dividends_response", ticker, kept, dropped)


def parse_news_response(ticker: str, payload: Any) -> Iterator[NewsArticleRow]:
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return
    side = _SideRows(NewsArticleRow, ticker, "parse_news_response")
    try:
        for row in payload:
            if not isinstance(row, dict):
                side.drop()
                continue
            published_at = _parse_datetime(row.get("date"))
            title = row.get("title")
            if published_at is None or not title:
                side.drop()
                continue
            sentiment_polarity: float | None = None
            sentiment_pos: float | None = None
            sentiment_neg: float | None = None
            sentiment_neu: float | None = None
            sent_obj = row.get("sentiment")
            if isinstance(sent_obj, dict):
                sentiment_polarity = _coerce_optional_float(sent_obj.get("polarity"))
                sentiment_pos = _coerce_optional_float(sent_obj.get("pos"))
                sentiment_neg = _coerce_optional_float(sent_obj.get("neg"))
                sentiment_neu = _coerce_optional_float(sent_obj.get("neu"))
            elif isinstance(sent_obj, (int, float)):
                sentiment_polarity = float(sent_obj)
            article = side.row(
                published_at=published_at,
                title=title,
                url=row.get("link"),
                source_name=row.get("source") or row.get("source_name"),
                # `content` is deliberately not populated: storing every
                # article body would inflate the lake without a current
                # consumer. The schema column exists so a future flip can
                # begin populating it without a migration.
                content=None,
                symbols=_str_tuple(row.get("symbols")),
                tags=_str_tuple(row.get("tags")),
                sentiment=sentiment_polarity,
                sentiment_pos=sentiment_pos,
                sentiment_neg=sentiment_neg,
                sentiment_neu=sentiment_neu,
            )
            if article is not None:
                yield article
    finally:
        side.log()


def parse_insider_response(ticker: str, payload: Any) -> Iterator[InsiderTransactionRow]:
    """Parse ``/api/insider-transactions`` rows.

    Vendor field mapping:
      - ``transactionDate`` → ``transaction_date`` (actual trade date)
      - ``reportDate`` → ``filing_date`` (SEC filing date; lag = signal)
      - ``ownerCik`` → ``owner_cik``
      - ``ownerRelationship`` → ``owner_relation`` (categorical)
      - ``ownerTitle`` → ``owner_title`` (free text e.g. "CEO")
      - ``transactionAcquiredDisposed`` → ``acquired_disposed`` (A | D)
      - ``postTransactionAmount`` → ``post_transaction_amount``
      - ``link`` → ``sec_link`` (URL to the underlying Form 4)

    Derives ``value = shares * price`` when both are present.
    """
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return iter(())
    side = _SideRows(InsiderTransactionRow, ticker)
    for row in payload:
        if not isinstance(row, dict):
            continue
        tx_date = _parse_date(row.get("transactionDate") or row.get("date"))
        if tx_date is None:
            continue
        shares = _coerce_optional_float(row.get("transactionAmount"))
        price = _coerce_optional_float(row.get("transactionPrice"))
        value = (shares * price) if shares is not None and price is not None else None
        ad_raw = row.get("transactionAcquiredDisposed")
        acquired_disposed = ad_raw if ad_raw in ("A", "D") else None
        built = side.row(
            transaction_date=tx_date,
            filing_date=_parse_date(row.get("reportDate")),
            owner_name=row.get("ownerName"),
            owner_cik=row.get("ownerCik"),
            owner_relation=_normalize_owner_relation(row.get("ownerRelationship")),
            owner_title=row.get("ownerTitle"),
            transaction_code=row.get("transactionCode"),
            acquired_disposed=acquired_disposed,
            shares=shares,
            price=price,
            value=value,
            post_transaction_amount=_coerce_optional_float(row.get("postTransactionAmount")),
            sec_link=row.get("link") or row.get("secLink"),
        )
        if built is not None:
            yield built
    side.log()


def parse_sentiments_response(ticker: str, payload: Any) -> Iterator[NewsSentimentRow]:
    """EODHD sentiment endpoint returns ``{"<ticker>": [{date, count, normalized}, ...]}``."""
    _check_free_tier(payload)
    if isinstance(payload, dict):
        rows = payload.get(ticker) or next(iter(payload.values()), [])
    elif isinstance(payload, list):
        rows = payload
    else:
        return iter(())
    side = _SideRows(NewsSentimentRow, ticker)
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        d = _parse_date(row.get("date"))
        if d is None:
            continue
        built = side.row(
            date=d,
            sentiment=_coerce_optional_float(row.get("normalized")),
            article_count=_coerce_optional_int(row.get("count")),
        )
        if built is not None:
            yield built
    side.log()


def parse_splits_response(ticker: str, payload: Any) -> Iterator[StockSplitRow]:
    """Parse ``/api/splits/{TICKER}`` into StockSplitRow entries.

    EODHD returns ``[{"date": "YYYY-MM-DD", "split": "2.000000/1.000000"}, ...]``
    where the split string is ``"new/old"``; we emit ``ratio = new / old``
    (forward-split ratios > 1, reverse < 1).
    """
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return
    kept = 0
    dropped = 0
    try:
        for row in payload:
            if not isinstance(row, dict):
                dropped += 1
                continue
            d = _parse_date(row.get("date"))
            split_str = row.get("split")
            if d is None or not isinstance(split_str, str) or "/" not in split_str:
                dropped += 1
                continue
            try:
                new, old = split_str.split("/", 1)
                ratio = float(new) / float(old)
            except (ValueError, ZeroDivisionError):
                dropped += 1
                continue
            if ratio <= 0:
                dropped += 1
                continue
            kept += 1
            yield StockSplitRow(ticker=ticker, date=d, ratio=ratio)
    finally:
        _log_parse_drops("parse_splits_response", ticker, kept, dropped)


def parse_market_cap_response(ticker: str, payload: Any) -> Iterator[MarketCapRow]:
    """Parse ``/api/historical-market-cap/{TICKER}`` into MarketCapRow.

    EODHD returns a dict keyed by integer-string index
    (``{"0": {"date": "...", "value": ...}, "1": {...}, ...}``) rather
    than a list — we iterate values directly.
    """
    _check_free_tier(payload)
    if isinstance(payload, dict):
        rows = payload.values()
    elif isinstance(payload, list):
        rows = payload
    else:
        return iter(())
    side = _SideRows(MarketCapRow, ticker)
    for row in rows:
        if not isinstance(row, dict):
            continue
        d = _parse_date(row.get("date"))
        mcap = _coerce_optional_float(row.get("value"))
        if d is None or mcap is None or mcap < 0:
            continue
        built = side.row(date=d, market_cap=mcap)
        if built is not None:
            yield built
    side.log()


def parse_exchanges_response(payload: Any) -> Iterator[ExchangeInfo]:
    """Parse ``/api/exchanges-list`` rows into :class:`ExchangeInfo`.

    Vendor field mapping (PascalCase → canonical snake_case):
      ``Code → code``, ``Name → name``, ``Country → country``,
      ``Currency → currency``, ``CountryISO2 → country_iso2``,
      ``CountryISO3 → country_iso3``, ``OperatingMIC → operating_mic``.

    Rows missing ``Code`` are skipped (no usable identifier). The vendor's
    response includes virtual asset-class buckets (FOREX, CC, INDX, …)
    alongside real stock exchanges; both are passed through — callers
    decide whether to filter.
    """
    _check_free_tier(payload)
    if not isinstance(payload, list):
        return iter(())
    return _iter_exchanges(payload)


def _iter_exchanges(payload: list) -> Iterator[ExchangeInfo]:
    for row in payload:
        if not isinstance(row, dict):
            continue
        code = row.get("Code")
        if not code:
            continue
        yield ExchangeInfo(
            code=code,
            name=row.get("Name"),
            country=row.get("Country"),
            currency=row.get("Currency"),
            country_iso2=row.get("CountryISO2"),
            country_iso3=row.get("CountryISO3"),
            operating_mic=row.get("OperatingMIC"),
        )


# ---- multi-asset classification + parsers ---------------------------------

# Closed map: ticker suffix → AssetClass. Keys are upper-cased EODHD
# virtual exchanges; .US / .LSE / .XETRA / etc. fall through to "equity".
_ASSET_CLASS_SUFFIX_MAP: dict[str, AssetClass] = {
    "CC": "crypto",
    "COMM": "commodity",
    "GBOND": "bond",
}


def classify_asset_class(ticker: str) -> AssetClass:
    """Suffix-based AssetClass classifier for EODHD ticker strings.

    EODHD encodes the asset class in the ticker suffix: ``BTC-USD.CC``,
    ``GC.COMM``, ``US10Y.GBOND``. Equities use the exchange code
    (``AAPL.US``, ``VOD.LSE``); the equity case is open-ended so we
    treat it as the default — anything not in the explicit non-equity
    map falls through to ``"equity"``, which matches the migration 007
    backfill of pre-existing rows.
    """
    if "." not in ticker:
        return "equity"
    suffix = ticker.rsplit(".", 1)[1].upper()
    return _ASSET_CLASS_SUFFIX_MAP.get(suffix, "equity")


# Inverse of ``_ASSET_CLASS_SUFFIX_MAP``: AssetClass → EODHD virtual
# exchange code, for the three classes EODHD models as a single
# vendor-side bucket. ``equity`` has no entry here on purpose: equities
# live on dozens of real exchanges (US / LSE / XETRA / …) so there is
# no single code we could resolve to without making a silent guess.
_ASSET_CLASS_VIRTUAL_EXCHANGE_MAP: dict[AssetClass, str] = {
    cls: code for code, cls in _ASSET_CLASS_SUFFIX_MAP.items()
}


def eodhd_exchange_for_asset_class(asset_class: AssetClass) -> str | None:
    """Return EODHD's virtual exchange code for an asset class, or ``None``
    when the class doesn't map to a single exchange.

    Used by the CLI's ``--asset-class`` ergonomics so an operator can say
    ``stonks ingest prices --asset-class crypto`` without first learning
    that EODHD groups crypto under the ``CC`` virtual exchange. Equity
    has no mapping here (dozens of real exchanges) — callers fall back to
    requiring an explicit ``--exchange`` or ``--tickers`` for that class.
    """
    return _ASSET_CLASS_VIRTUAL_EXCHANGE_MAP.get(asset_class)


_CRYPTO_CONSENSUS_KEYWORDS: tuple[tuple[str, CryptoConsensusType], ...] = (
    # Order matters — broader / abbreviated terms after the more specific
    # ones so e.g. "delegated" beats "stake" and "dpos" beats "pos".
    ("delegated", "delegated_proof_of_stake"),
    ("dpos", "delegated_proof_of_stake"),
    ("stake", "proof_of_stake"),
    ("pos", "proof_of_stake"),
    ("work", "proof_of_work"),
    ("pow", "proof_of_work"),
    # Vendors do explicitly say "Other" — pass it through rather than
    # collapsing into the "unknown vocabulary" bucket below.
    ("other", "other"),
)


def _normalize_consensus_type(raw: Any) -> CryptoConsensusType | None:
    """Map EODHD's free-form ``ConsensusType`` strings ('Proof-of-Work',
    'Proof of Stake', 'PoS', 'DPoS', …) into the schema's closed Literal.

    Returns ``None`` for unknown vendor strings (and logs them, so the
    keyword table can be extended when EODHD coins something new) —
    that's distinct from the explicit ``"other"`` literal, which we
    emit when the vendor *said* "Other".
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return None
    for needle, value in _CRYPTO_CONSENSUS_KEYWORDS:
        if needle in text:
            return value
    _log_unknown_vendor_value("eodhd.normalize.unknown_consensus_type", raw)
    return None


def _split_crypto_pair(general: dict, ticker: str) -> tuple[str | None, str | None]:
    """Derive base / quote symbols for a crypto pair.

    EODHD's crypto ``General.Code`` is the *full* pair (``"BTC-USD"``)
    and ``CurrencyCode`` is the quote (``"USD"``). The base symbol
    isn't exposed as its own field, so we always derive it from the
    ticker prefix when it carries a ``-`` separator. ``CurrencyCode``
    wins for quote when present; otherwise we fall back to the second
    half of the prefix.
    """
    quote = general.get("CurrencyCode")
    base: str | None = None
    prefix = ticker.rsplit(".", 1)[0]
    if "-" in prefix:
        base_default, quote_default = prefix.split("-", 1)
        base = base_default
        quote = quote or quote_default
    return base, quote


def _build_row_or_field_error(row_cls, ticker: str, /, **kwargs: Any) -> Any:
    """Construct a Pydantic row, translating any ``ValidationError`` into
    an :class:`EodhdFieldParseError` that names the vendor + ticker
    first. The pipeline's per-ticker soft-fail catches ``DataSourceError``,
    so the run continues with this ticker recorded as failed — but the
    error message reads like a vendor data-quality issue, not a schema
    bug.
    """
    try:
        return row_cls(**kwargs)
    except ValidationError as exc:
        raise EodhdFieldParseError(
            f"eodhd {row_cls.__name__} validation failed for {ticker}: {exc}"
        ) from exc


def parse_crypto_profile_response(ticker: str, payload: Any) -> CryptoProfileRow | None:
    """Build a :class:`CryptoProfileRow` from EODHD's crypto fundamentals
    payload.

    Returns ``None`` for non-dict payloads (free-tier blocks, transport
    errors), so the caller can no-op without a special case. When EODHD
    returns the dict but lacks the supply / blockchain block, the row
    still carries the ticker (and base/quote derived from the symbol)
    so identity is captured.

    Vendor data-quality failures (negative supply, supply chain
    inversion, …) raise :class:`EodhdFieldParseError` with the ticker
    named up front so the pipeline's failure log is actionable.
    """
    if not isinstance(payload, dict):
        return None
    general = payload.get("General") or {}
    components = payload.get("Components") or {}
    base, quote = _split_crypto_pair(general if isinstance(general, dict) else {}, ticker)
    components_dict = components if isinstance(components, dict) else {}
    return _build_row_or_field_error(
        CryptoProfileRow,
        ticker,
        ticker=ticker,
        base_symbol=base,
        quote_symbol=quote,
        blockchain=components_dict.get("Blockchain"),
        consensus_type=_normalize_consensus_type(components_dict.get("ConsensusType")),
        circulating_supply=components_dict.get("CirculatingSupply"),
        total_supply=components_dict.get("TotalSupply"),
        max_supply=components_dict.get("MaxSupply"),
        supply_snapshot_date=None,
    )


_BOND_ISSUER_KEYWORDS: tuple[tuple[str, BondIssuerKind], ...] = (
    ("sovereign", "sovereign"),
    ("government", "sovereign"),
    ("treasury", "sovereign"),
    ("supranational", "supranational"),
    ("agency", "agency"),
    ("municipal", "municipal"),
    ("muni", "municipal"),
    ("corporate", "corporate"),
    ("corp", "corporate"),
    # Pass through an explicit "Other" from the vendor; unknown strings
    # below fall through to ``None`` + a log line.
    ("other", "other"),
)
_BOND_KIND_KEYWORDS: tuple[tuple[str, BondKind], ...] = (
    ("treasury", "treasury"),
    ("zero", "zero_coupon"),
    ("municipal", "municipal"),
    ("muni", "municipal"),
    ("corporate", "corporate"),
    ("corp", "corporate"),
    ("other", "other"),
)


def _normalize_issuer_kind(raw: Any) -> BondIssuerKind | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return None
    for needle, value in _BOND_ISSUER_KEYWORDS:
        if needle in text:
            return value
    _log_unknown_vendor_value("eodhd.normalize.unknown_issuer_kind", raw)
    return None


def _normalize_bond_kind(raw: Any) -> BondKind | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return None
    for needle, value in _BOND_KIND_KEYWORDS:
        if needle in text:
            return value
    _log_unknown_vendor_value("eodhd.normalize.unknown_bond_kind", raw)
    return None


def _parse_iso_date(raw: Any) -> date | None:
    if not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def parse_bond_profile_response(ticker: str, payload: Any) -> BondProfileRow | None:
    """Build a :class:`BondProfileRow` from EODHD's bond fundamentals
    payload (under the ``BondData`` key, when present).

    Returns ``None`` for non-dict payloads. Tickers EODHD has registered
    but exposes no bond-specific data for produce a ticker-only row so
    the instrument exists in our profile surface.
    """
    if not isinstance(payload, dict):
        return None
    bond_data = payload.get("BondData") or {}
    general = payload.get("General") or {}
    if not isinstance(bond_data, dict):
        bond_data = {}
    if not isinstance(general, dict):
        general = {}
    return _build_row_or_field_error(
        BondProfileRow,
        ticker,
        ticker=ticker,
        issuer_name=bond_data.get("Issuer"),
        issuer_kind=_normalize_issuer_kind(bond_data.get("IssuerType")),
        bond_kind=_normalize_bond_kind(bond_data.get("BondType")),
        coupon_rate=bond_data.get("CouponRate"),
        coupon_frequency=bond_data.get("CouponFrequency"),
        face_value=bond_data.get("FaceValue"),
        currency=bond_data.get("Currency") or general.get("CurrencyCode"),
        issue_date=_parse_iso_date(bond_data.get("IssueDate")),
        maturity_date=_parse_iso_date(bond_data.get("MaturityDate")),
        credit_rating=bond_data.get("CreditRating"),
    )


_COMMODITY_KIND_KEYWORDS: tuple[tuple[str, CommodityContractKind], ...] = (
    ("continuous", "continuous"),
    ("futures", "futures"),
    ("future", "futures"),
    ("spot", "spot"),
    ("index", "index"),
    ("other", "other"),
)


def _normalize_contract_kind(raw: Any) -> CommodityContractKind | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if not text:
        return None
    for needle, value in _COMMODITY_KIND_KEYWORDS:
        if needle in text:
            return value
    _log_unknown_vendor_value("eodhd.normalize.unknown_contract_kind", raw)
    return None


def parse_commodity_contract_response(ticker: str, payload: Any) -> CommodityContractRow | None:
    """Build a :class:`CommodityContractRow` from EODHD's commodity
    fundamentals payload (under the ``ContractData`` key, when present).

    Returns ``None`` for non-dict payloads. Tickers without contract
    metadata produce a ticker-only row.
    """
    if not isinstance(payload, dict):
        return None
    contract_data = payload.get("ContractData") or {}
    if not isinstance(contract_data, dict):
        contract_data = {}
    return _build_row_or_field_error(
        CommodityContractRow,
        ticker,
        ticker=ticker,
        underlying_symbol=contract_data.get("UnderlyingSymbol"),
        contract_kind=_normalize_contract_kind(contract_data.get("ContractType")),
        contract_month=contract_data.get("ContractMonth"),
        expiry_date=_parse_iso_date(contract_data.get("ExpiryDate")),
        contract_size=contract_data.get("ContractSize"),
        contract_unit=contract_data.get("ContractUnit"),
    )


# ---- macroeconomic-indicator parser (pure, unit-tested) -------------------


def parse_macro_indicators_response(
    country_iso: str,
    indicator: str,
    payload: Any,
) -> Iterator[MacroIndicatorRow]:
    """Parse the EODHD ``/macro-indicator/{country}`` payload into rows.

    The vendor returns a JSON array of ``{CountryCode, CountryName,
    Indicator, Date, Period, Value}`` entries. We anchor each row to the
    *requested* ``country_iso`` + ``indicator`` (rather than trusting the
    body's CountryCode / Indicator) so the time series stays coherent
    even if a vendor inconsistency disagrees with the URL. Rows whose
    ``Date`` doesn't parse are dropped; rows with ``Value=null`` are
    kept (the observation date is still meaningful — the vendor knows
    the series exists for that date but the data point isn't published).

    The caller-supplied ``indicator`` is normalized to lower_snake_case
    so user input ("Real GDP Total") and the vendor's catalog keys
    (``real_gdp_total``) collapse into the same lake column value.
    """
    _check_free_tier(payload)
    canonical_country = country_iso.upper()
    canonical_indicator = _normalize_macro_indicator(indicator)
    # Degenerate indicator ("---", "   ", "") collapses to "" — yield
    # nothing rather than constructing rows that would each trip
    # ``MacroIndicatorRow.indicator``'s min_length=1 validator. Same
    # early-out shape as the per-row drop on unparseable Date.
    if not canonical_indicator:
        return
    kept = 0
    dropped = 0
    # ``isinstance`` guard lives inside the try so the ``finally``-guarded
    # drop log fires even when the vendor returns an unexpected non-list
    # payload (e.g. an empty ``{}`` on a 200) — that's the silent-corruption
    # signal the log was added to surface.
    try:
        if not isinstance(payload, list):
            dropped += 1
            return
        for row in payload:
            if not isinstance(row, dict):
                dropped += 1
                continue
            observation_date = _parse_date(row.get("Date"))
            if observation_date is None:
                dropped += 1
                continue
            kept += 1
            yield MacroIndicatorRow(
                country_iso=canonical_country,
                indicator=canonical_indicator,
                observation_date=observation_date,
                period=_normalize_macro_period(row.get("Period")),
                country_name=row.get("CountryName")
                if isinstance(row.get("CountryName"), str)
                else None,
                value=_coerce_optional_float(row.get("Value")),
            )
    finally:
        _log_parse_drops("parse_macro_indicators_response", canonical_country, kept, dropped)


# ---- HTTP client ------------------------------------------------------------


def _profile_parts(ticker: str, fundamentals: Any) -> dict[str, Any]:
    """The :class:`MetadataBundle` fields one ``/fundamentals`` payload
    fills: profile, snapshot, analysts, holders, ESG, officers, shares
    outstanding and employees."""
    bundle_parts: dict[str, Any] = {}
    profile = parse_profile_from_fundamentals(ticker, fundamentals)
    if profile is not None:
        bundle_parts["profile"] = profile
    snapshot = parse_ticker_snapshot_from_fundamentals(ticker, fundamentals)
    if snapshot is not None:
        bundle_parts["ticker_snapshot"] = snapshot
    bundle_parts["earnings_announcements"] = tuple(
        parse_earnings_announcements_from_fundamentals(ticker, fundamentals)
    )
    bundle_parts["analyst_forecasts"] = tuple(
        parse_analyst_forecasts_from_fundamentals(ticker, fundamentals)
    )
    rating = parse_analyst_ratings_from_fundamentals(ticker, fundamentals)
    if rating is not None:
        bundle_parts["analyst_ratings"] = (rating,)
    bundle_parts["institutional_holders"] = tuple(
        parse_holders_from_fundamentals(ticker, fundamentals)
    )
    esg_snap, esg_activities = parse_esg_from_fundamentals(ticker, fundamentals)
    if esg_snap is not None:
        bundle_parts["esg_snapshot"] = esg_snap
    if esg_activities:
        bundle_parts["esg_activities"] = tuple(esg_activities)
    bundle_parts["cross_listings"] = tuple(
        parse_cross_listings_from_fundamentals(ticker, fundamentals)
    )
    bundle_parts["officers"] = tuple(parse_officers_from_fundamentals(ticker, fundamentals))
    # Full shares-outstanding history from fundamentals.outstandingShares;
    # falls back to empty tuple if the section is missing.
    bundle_parts["shares_outstanding"] = tuple(
        parse_shares_outstanding_history(ticker, fundamentals)
    )
    ec = parse_employee_count_snapshot(ticker, fundamentals)
    if ec is not None:
        bundle_parts["employee_count"] = (ec,)
    return bundle_parts


# Equity ``fetch_metadata`` fans out to seven endpoints concurrently.
_METADATA_WORKERS = 7
#: The most rows one insider answer holds. There is no way to page further.
_INSIDERS_LIMIT = 1000


def _by_symbol(source: EodhdDataSource, ticker: str) -> dict[str, str]:
    return {"fmt": "json", "s": ticker}


def _news_params(source: EodhdDataSource, ticker: str) -> dict[str, str]:
    limit = source._news_limit
    return _by_symbol(source, ticker) | ({} if limit is None else {"limit": str(limit)})


def _insider_params(source: EodhdDataSource, ticker: str) -> dict[str, str]:
    # without a start the endpoint answers the last year only
    return {
        "fmt": "json",
        "code": ticker,
        "from": "1990-01-01",
        "limit": str(_INSIDERS_LIMIT),
    }


@dataclass(frozen=True)
class _PartEndpoint:
    """How one part of a company's data is asked for and read."""

    name: str
    path: str
    parse: Callable[[str, Any], dict[str, Any]]
    params: Callable[[EodhdDataSource, str], dict[str, str]] = lambda source, ticker: {
        "fmt": "json"
    }
    #: An answer with this many rows is probably cut (``None``: no limit).
    limit: int | None = None

    def ask(self, source: EodhdDataSource, ticker: str) -> Any:
        return source._get_json(self.path.format(ticker=ticker), self.params(source, ticker))

    def read(self, ticker: str, payload: Any) -> dict[str, Any]:
        """The :class:`MetadataBundle` fields ``payload`` fills."""
        if self.limit is not None and isinstance(payload, list) and len(payload) >= self.limit:
            _PARSER_LOG.warning(
                "eodhd.answer_full", endpoint=self.name, ticker=ticker, rows=len(payload)
            )
        return self.parse(ticker, payload)


def _rows_into(
    field: str, parse: Callable[[str, Any], Iterable[Any]]
) -> Callable[[str, Any], dict[str, Any]]:
    return lambda ticker, payload: {field: tuple(parse(ticker, payload))}


#: Every metadata part, for :meth:`EodhdDataSource.fetch_metadata_parts` and
#: :meth:`EodhdDataSource.fetch_company_data` alike.
_PART_ENDPOINTS: dict[CompanyPart, _PartEndpoint] = {
    "profile": _PartEndpoint("fundamentals", "/fundamentals/{ticker}", _profile_parts),
    "dividends": _PartEndpoint(
        "dividends", "/div/{ticker}", _rows_into("dividends", parse_dividends_response)
    ),
    "splits": _PartEndpoint(
        "splits", "/splits/{ticker}", _rows_into("splits", parse_splits_response)
    ),
    "market_cap": _PartEndpoint(
        "market_cap",
        "/historical-market-cap/{ticker}",
        _rows_into("market_cap_history", parse_market_cap_response),
    ),
    "news": _PartEndpoint("news", "/news", _rows_into("news", parse_news_response), _news_params),
    "sentiment": _PartEndpoint(
        "sentiments",
        "/sentiments",
        _rows_into("news_sentiment", parse_sentiments_response),
        _by_symbol,
    ),
    "insiders": _PartEndpoint(
        "insider",
        "/insider-transactions",
        _rows_into("insider_transactions", parse_insider_response),
        _insider_params,
        limit=_INSIDERS_LIMIT,
    ),
}
#: Parts whose gap matters for any reason, the plan too: a held position
#: waits for its split, so it must not read as "there are none".
_ALWAYS_NAMED: frozenset[CompanyPart] = frozenset({"dividends", "splits"})


class EodhdDataSource(DataSource):
    source_id = "eodhd"
    statement_terms = "owner_plan"
    serves_parts = frozenset(COMPANY_PARTS)

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://eodhd.com/api",
        timeout_seconds: int = 30,
        max_retries: int = 3,
        retry_backoff_seconds: float = 1.0,
        session: requests.Session | None = None,
        *,
        metadata_workers: int = _METADATA_WORKERS,
        news_limit: int | None = None,
        call_costs: EodhdCallCosts | None = None,
    ):
        if not api_key:
            raise ValueError("EODHD api_key is required")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._backoff = retry_backoff_seconds
        self._session = session or requests.Session()
        self._log = get_logger("stonks.ingest.sources.eodhd")
        # One worker pool per source instance, created on first use and
        # shared by every ``fetch_metadata`` call (a pool per ticker spawned
        # and tore down up to seven threads each time). Jobs never wait on
        # each other, so concurrent callers only queue — no deadlock risk.
        self._executor: ThreadPoolExecutor | None = None
        self._executor_lock = threading.Lock()
        self._metadata_workers = max(1, metadata_workers)
        #: Articles per ``/news`` request (``None``: the vendor default).
        self._news_limit = news_limit
        self._costs = call_costs or _DEFAULT_COSTS
        self._meter: RequestMeter | None = None

    def set_request_meter(self, meter: RequestMeter | None) -> None:
        self._meter = meter

    def fetch_usage(self) -> ApiUsage | None:
        """The account's calls today from ``/user`` (which costs nothing)."""
        data = self._get_json("/user")
        if not isinstance(data, dict):
            raise DataSourceError(f"unexpected /user payload: {type(data).__name__}")
        used = _coerce_optional_int(data.get("apiRequests"))
        if used is None:
            raise DataSourceError("the /user payload has no apiRequests count")
        return ApiUsage(
            used_today=used,
            daily_limit=_coerce_optional_int(data.get("dailyRateLimit")),
            day=_parse_date(data.get("apiRequestsDate")),
        )

    def close(self) -> None:
        """Shut down the metadata worker pool (idempotent). Optional: idle
        workers also exit when the source is garbage-collected or at
        interpreter shutdown."""
        with self._executor_lock:
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=True)

    def __enter__(self) -> EodhdDataSource:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _metadata_executor(self) -> ThreadPoolExecutor:
        with self._executor_lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._metadata_workers, thread_name_prefix="eodhd-metadata"
                )
            return self._executor

    def list_exchanges(self) -> list[ExchangeInfo]:
        url = f"{self._base_url}/exchanges-list"
        data = self._get(url, params={"fmt": "json"})
        return list(parse_exchanges_response(data))

    def list_tickers(self, exchange: str) -> list[str]:
        return [s.ticker for s in self.list_symbols(exchange)]

    def list_symbols(self, exchange: str) -> list[SymbolListing]:
        # EODHD's `delisted=1` returns *only* delisted entries (verified
        # empirically: the active-only and delisted=1 sets are disjoint), so
        # to surface the full survivorship-bias-free universe we issue both
        # calls and concatenate. Order is preserved (active first, then
        # delisted) and duplicates are dropped defensively in case the vendor
        # ever changes the semantics.
        url = f"{self._base_url}/exchange-symbol-list/{exchange}"
        active = self._get(url, params={"fmt": "json"})
        delisted = self._get(url, params={"fmt": "json", "delisted": "1"})
        # If either response isn't the list we expect, log loudly *before*
        # falling through. A silent skip here would re-introduce survivorship
        # bias on the delisted side without anyone noticing.
        for label, data in (("active", active), ("delisted", delisted)):
            if not isinstance(data, list):
                self._log.warning(
                    "eodhd.list_tickers.unexpected_payload_shape",
                    exchange=exchange,
                    leg=label,
                    payload_type=type(data).__name__,
                    note=(
                        "expected a JSON list; "
                        + (
                            "delisted leg failed → returned universe is survivorship-biased"
                            if label == "delisted"
                            else "active leg failed → returned universe is incomplete"
                        )
                    ),
                )
        out: list[SymbolListing] = []
        seen: set[str] = set()
        for data, is_delisted in ((active, False), (delisted, True)):
            if not isinstance(data, list):
                continue
            for row in data:
                if not isinstance(row, dict) or "Code" not in row:
                    continue
                listing = _parse_symbol_row(row, exchange, is_delisted)
                if listing is None or listing.ticker in seen:
                    continue
                seen.add(listing.ticker)
                out.append(listing)
        return out

    def fetch_bulk_eod(self, exchange: str, day: date) -> list[RawPriceBar]:
        """One call for every symbol's bar on ``day`` (paid plans; the free
        tier answers with an error, raised as :class:`EodhdFreeTierError`).
        One more call reads the splits since when a bar moved since."""
        url = f"{self._base_url}/eod-bulk-last-day/{exchange}"
        data = self._get(url, params={"fmt": "json", "date": day.isoformat()})
        return self._bulk_volume_as_traded(parse_bulk_eod_response(exchange, data), day)

    def fetch_prices(
        self, ticker: str, since: date | None = None, until: date | None = None
    ) -> Iterable[RawPriceBar]:
        url = f"{self._base_url}/eod/{ticker}"
        params: dict[str, str] = {"fmt": "json"}
        if since is not None:
            params["from"] = since.isoformat()
        if until is not None:
            params["to"] = until.isoformat()
        data = self._get(url, params=params)
        rows = list(parse_prices_response(ticker, data))
        return volume_as_traded(rows, self._splits_since(ticker, rows))

    # ---- share volume (ingest/share_volume.py) ----

    def _splits_since(self, ticker: str, rows: Sequence[RawPriceBar]) -> list[Split]:
        """The ticker's splits, asked for only when ``rows`` may hold one. A
        failed request fails the fetch, so a volume of an unknown basis is
        never stored. HTTP 404: the ticker has none."""
        if classify_asset_class(ticker) != "equity" or not may_hold_split(rows):
            return []
        try:
            payload = self._get_json(f"/splits/{ticker}")
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                return []
            raise
        pairs = ((s.date, s.ratio) for s in parse_splits_response(ticker, payload))
        return split_events(ticker, pairs, today=utc_today(SYSTEM_CLOCK))

    def _bulk_volume_as_traded(self, rows: list[RawPriceBar], day: date) -> list[RawPriceBar]:
        """A bulk day's rows with their volume as traded. The split calendar
        names every split since in one call. A bar that moved more than its
        calendar entries and a dividend explain is looked up on its own, and
        so is every such bar on a plan without the calendar."""
        moved = [r for r in rows if may_hold_split([r])]
        listed: dict[str, list[Split]] = {}
        if any(classify_asset_class(r.ticker) == "equity" for r in moved):
            listed = self._calendar_splits(day + timedelta(days=1))
        for row in moved:
            if unexplained_move(row, listed.get(row.ticker, [])):
                listed[row.ticker] = self._splits_since(row.ticker, [row])
        return [bar for row in rows for bar in volume_as_traded([row], listed.get(row.ticker, []))]

    def _calendar_splits(self, since: date) -> dict[str, list[Split]]:
        """Every split from ``since`` to today by ticker, empty when the plan
        has no split calendar."""
        today = utc_today(SYSTEM_CLOCK)
        if since > today:
            return {}
        try:
            events = self.fetch_split_calendar(since, today)
        except EodhdFreeTierError:
            self._log.info("eodhd.split_calendar.not_in_plan")
            return {}
        out: dict[str, list[Split]] = {}
        for event in events:
            if event.old_shares and event.new_shares:
                pairs = [(event.split_date, event.new_shares / event.old_shares)]
                out.setdefault(event.ticker, []).extend(
                    split_events(event.ticker, pairs, today=today)
                )
        return out

    def serves_trades(self, ticker: str) -> bool:
        return ticker.upper().endswith(".US")

    def fetch_trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        """US trades from ``/ticks`` (REQ-LEAD-TICK-2). The vendor's bounds
        are whole seconds and both count, so the last second is cut here."""
        if not self.serves_trades(ticker):
            raise UnsupportedCapabilityError(
                f"{self.source_id} serves trade by trade history of US listings only ({ticker!r})"
            )
        params = {
            "fmt": "json",
            "s": ticker.upper().removesuffix(".US"),
            "from": str(math.floor(start.timestamp())),
            "to": str(math.ceil(end.timestamp())),
        }
        try:
            trades = parse_ticks_response(ticker, self._get(f"{self._base_url}/ticks/", params))
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                raise UnknownSymbolError(f"EODHD has no trades of {ticker}.") from exc
            raise
        except EodhdFreeTierError as exc:
            raise PlanLacksDataError(
                "The EODHD plan of this install does not include trade by trade history. "
                "Fills and charts go on with minute bars."
            ) from exc
        lo, hi = (when.astimezone(UTC).replace(tzinfo=None) for when in (start, end))
        inside = (trades["timestamp"] >= lo) & (trades["timestamp"] < hi)
        return trades.loc[inside].reset_index(drop=True)

    def fetch_option_quotes(
        self, underlying: str, since: date | None = None, until: date | None = None
    ) -> Iterable[OptionQuoteRow]:
        """US option EOD quotes from the EODHD Marketplace options API
        (a separate subscription; see ``eodhd_options``)."""
        return list(fetch_option_quotes(self._get, self._base_url, underlying, since, until))

    def fetch_fx_rates(
        self,
        base: str,
        quote: str,
        since: date | None = None,
        until: date | None = None,
    ) -> Iterable[FxRateRow]:
        """Daily closes of the ``{BASE}{QUOTE}.FOREX`` pair as FX rates."""
        base, quote = base.upper(), quote.upper()
        url = f"{self._base_url}/eod/{base}{quote}.FOREX"
        params: dict[str, str] = {"fmt": "json"}
        if since is not None:
            params["from"] = since.isoformat()
        if until is not None:
            params["to"] = until.isoformat()
        return parse_fx_response(base, quote, self._get(url, params=params))

    def fetch_fundamentals(self, ticker: str) -> FinancialStatementsBundle:
        # Income/balance/cashflow statements are equity-only. Crypto/bond/
        # commodity tickers don't have an issuer with financial statements,
        # so we short-circuit instead of issuing an HTTP call that would
        # come back empty (or, on EODHD, with a free-tier text error).
        asset_class = classify_asset_class(ticker)
        if asset_class != "equity":
            self._log.info(
                "eodhd.fundamentals.skipped_non_equity",
                ticker=ticker,
                asset_class=asset_class,
            )
            return FinancialStatementsBundle()
        url = f"{self._base_url}/fundamentals/{ticker}"
        data = self._get(url, params={"fmt": "json"})
        return parse_financial_statements_response(ticker, data)

    def fetch_fund_holdings(self, fund: str) -> Iterable[FundHoldingRow]:
        """A fund's holdings from the ``ETF_Data`` block of ``/fundamentals``
        (roadmap 23.14). A stock returns no rows."""
        data = self._get(f"{self._base_url}/fundamentals/{fund}", params={"fmt": "json"})
        _check_free_tier(data)
        return parse_fund_holdings_from_fundamentals(fund, data)

    # EODHD natively supports 1-minute, 5-minute, and 1-hour bars on the
    # /api/intraday endpoint. Everything else is derived via aggregation.
    _INTRADAY_NATIVE = frozenset({"1m", "5m", "1h"})
    #: The longest range one intraday request may span, by interval.
    INTRADAY_SPAN_DAYS: ClassVar[Mapping[str, int]] = MappingProxyType(
        {"1m": 120, "5m": 600, "1h": 7200}
    )

    def intraday_span_days(self, interval: Interval) -> int | None:
        return self.INTRADAY_SPAN_DAYS.get(interval.code)

    def fetch_intraday_bars(
        self,
        ticker: str,
        interval: Interval,
        since: date | None = None,
        until: date | None = None,
    ) -> Iterable[IntradayBar]:
        if interval.code not in self._INTRADAY_NATIVE:
            raise UnsupportedIntervalError(
                f"EODHD intraday supports {sorted(self._INTRADAY_NATIVE)}; "
                f"use aggregation for {interval.code!r}"
            )
        url = f"{self._base_url}/intraday/{ticker}"
        params: dict[str, str] = {"fmt": "json", "interval": interval.code}
        if since is not None:
            params["from"] = str(
                int(datetime(since.year, since.month, since.day, tzinfo=UTC).timestamp())
            )
        if until is not None:
            params["to"] = str(
                int(
                    datetime(until.year, until.month, until.day, 23, 59, 59, tzinfo=UTC).timestamp()
                )
            )
        data = self._get(url, params=params)
        return list(parse_intraday_response(ticker, data))

    def list_macro_indicators(self) -> Sequence[str]:
        return EODHD_MACRO_INDICATORS

    def fetch_macro_indicator(
        self,
        country_iso: str,
        indicator: str = EODHD_DEFAULT_MACRO_INDICATOR,
    ) -> Iterable[MacroIndicatorRow]:
        """Pull one macroeconomic time series for a country.

        Calls ``GET /macro-indicator/{COUNTRY}?indicator={key}`` (vendor
        documents COUNTRY as ISO 3166-1 alpha-3). The series stretches
        back to roughly December 1960 for most indicators; vendors omit
        years where the data point isn't published, so the returned
        sequence may be sparse without that being a transport error.

        ``country_iso`` is uppercased and ``indicator`` is collapsed to
        canonical lower_snake_case before issuing the request, so callers
        passing ``"usa"`` / ``"Real GDP Total"`` end up at the same
        endpoint as the vendor's catalog keys.
        """
        canonical_country = country_iso.strip().upper()
        # ``isalpha()`` returns True for non-ASCII letters (Greek, Cyrillic,
        # accented Latin); the explicit ``isascii()`` guard keeps the check
        # aligned with the "three ASCII letters" docstring promise. Raised
        # as ``DataSourceError`` (not bare ``ValueError``) so the pipeline's
        # ``_SOFT_FAIL_EXCEPTIONS`` catches it as a per-pair soft-fail
        # rather than aborting the whole multi-country run.
        if (
            len(canonical_country) != 3
            or not canonical_country.isascii()
            or not canonical_country.isalpha()
        ):
            raise DataSourceError(
                f"country_iso must be ISO 3166-1 alpha-3 (e.g. 'USA'); got {country_iso!r}"
            )
        canonical_indicator = _normalize_macro_indicator(indicator)
        if not canonical_indicator:
            raise DataSourceError(f"indicator must be a non-empty string; got {indicator!r}")
        url = f"{self._base_url}/macro-indicator/{canonical_country}"
        params = {"fmt": "json", "indicator": canonical_indicator}
        data = self._get(url, params=params)
        return list(
            parse_macro_indicators_response(
                country_iso=canonical_country,
                indicator=canonical_indicator,
                payload=data,
            )
        )

    # ---- event calendars (roadmap 20.7; parsers in eodhd_calendar.py) -------

    def fetch_earnings_calendar(
        self, start: date, end: date, tickers: Sequence[str] | None = None
    ) -> list[EarningsEventRow]:
        from stonks.ingest.sources import eodhd_calendar

        return eodhd_calendar.fetch_earnings(self._get_json, start, end, tickers)

    def fetch_dividend_calendar(
        self, start: date, end: date, tickers: Sequence[str] | None = None
    ) -> list[DividendEventRow]:
        from stonks.ingest.sources import eodhd_calendar

        return eodhd_calendar.fetch_dividends(self._get_json, start, end, tickers)

    def fetch_economic_events(
        self, start: date, end: date, countries: Sequence[str] | None = None
    ) -> list[EconomicEventRow]:
        from stonks.ingest.sources import eodhd_calendar

        return eodhd_calendar.fetch_economic(self._get_json, start, end, countries)

    # ---- reference data (parsers in eodhd_reference.py) ----------------------

    def fetch_index_components(self, index_code: str, as_of: date) -> IndexComponentsRow:
        from stonks.ingest.sources import eodhd_reference

        return eodhd_reference.fetch_index_components(self._get_json, index_code, as_of)

    def fetch_exchange_details(self, exchange: str, start: date, end: date) -> ExchangeDetailsRow:
        from stonks.ingest.sources import eodhd_reference

        return eodhd_reference.fetch_exchange_details(self._get_json, exchange, start, end)

    def fetch_treasury_rates(self, curve: TreasuryCurve, year: int) -> list[TreasuryRateRow]:
        from stonks.ingest.sources import eodhd_reference

        return eodhd_reference.fetch_treasury(self._get_json, curve, year)

    def fetch_ipo_calendar(self, start: date, end: date) -> list[IpoEventRow]:
        from stonks.ingest.sources import eodhd_reference

        return eodhd_reference.fetch_ipos(self._get_json, start, end)

    def fetch_split_calendar(self, start: date, end: date) -> list[SplitEventRow]:
        from stonks.ingest.sources import eodhd_reference

        return eodhd_reference.fetch_splits(self._get_json, start, end)

    def fetch_identifiers(self, exchange: str, offset: int, limit: int) -> IdentifierPage:
        from stonks.ingest.sources import eodhd_reference

        return eodhd_reference.fetch_identifiers(
            self._get_json, exchange, offset=offset, limit=limit
        )

    def fetch_metadata(self, ticker: str) -> MetadataBundle:
        return self.fetch_metadata_parts(ticker, METADATA_PARTS)

    def fetch_metadata_parts(self, ticker: str, parts: Collection[CompanyPart]) -> MetadataBundle:
        """Assemble the metadata bundle by hitting one EODHD endpoint per
        part asked for (seven for all of them) in parallel
        (``requests.Session`` is thread-safe for concurrent GETs).

        Each sub-fetch is wrapped in free-tier / network error tolerance:
        a subscription-blocked or transport error on one endpoint leaves the
        corresponding bundle field empty; other fields still populate. If
        *every* endpoint fails with a transport-class error (network/JSON
        decode), the whole fetch raises ``EodhdAllEndpointsFailedError``
        rather than returning an empty bundle that looks like a successful
        free-tier user — that's the difference between "vendor said no
        data" and "we couldn't reach the vendor at all." A part that could
        not be read is named in ``failed_parts``, so it does not read as
        "there are none". One the plan lacks or the vendor has nothing for
        (a 404) is not named, except splits and dividends: a held position
        waits for them.

        The single ``/fundamentals`` payload contributes the lion's share —
        profile, ticker_snapshot, holders, earnings_announcements,
        analyst_forecasts, analyst_ratings, esg_snapshot/activities,
        cross_listings, officers, shares_outstanding history, employee_count.

        Non-equity tickers (crypto/bond/commodity) take a narrower path:
        only the ``/fundamentals`` endpoint is queried (it returns the
        per-class profile fields we model), and the equity-shaped sub-fetches
        (dividends, splits, market_cap, news, insider, sentiments) are
        skipped — they don't apply.
        """
        if classify_asset_class(ticker) != "equity":
            if "profile" not in parts:
                return MetadataBundle()
            return self._fetch_metadata_non_equity(ticker)
        jobs = {part: e for part, e in _PART_ENDPOINTS.items() if part in parts}
        if not jobs:
            return MetadataBundle()

        # Concurrent dict writes from worker threads — Python's GIL makes
        # ``dict[str] = str`` atomic, and each worker writes a unique key,
        # so no extra synchronization is needed.
        errors: dict[str, str] = {}
        pool = self._metadata_executor()
        futures = {
            part: pool.submit(
                self._try,
                partial(e.ask, self, ticker),
                endpoint=e.name,
                ticker=ticker,
                errors=errors,
            )
            for part, e in jobs.items()
        }
        results = {part: future.result() for part, future in futures.items()}

        kinds = list(errors.values())
        if len(kinds) == len(jobs) and "free_tier" not in kinds:
            # Every endpoint failed with a network/HTTP/JSON error — that's
            # a real outage, not a steady-state empty bundle. Surface it so
            # the pipeline can record this ticker as failed.
            raise _all_failed(kinds)(
                f"all {len(jobs)} metadata endpoints failed for {ticker} with transport errors"
            )

        bundle_parts: dict[str, Any] = {
            "failed_parts": tuple(
                part
                for part, e in jobs.items()
                if errors.get(e.name) in ("outage", "refused")
                or (part in _ALWAYS_NAMED and e.name in errors)
            )
        }
        for part, e in jobs.items():
            if results[part] is not None:
                bundle_parts.update(e.read(ticker, results[part]))
        return MetadataBundle(**bundle_parts)

    def fetch_company_data(self, ticker: str, parts: Collection[CompanyPart]) -> CompanyData:
        """Only the ``parts`` asked for, one request each, in this thread.

        ``profile``, ``statements`` and ``fund_holdings`` share one
        ``/fundamentals`` response, so asking for all three costs one
        request (``fetch_metadata`` plus ``fetch_fundamentals`` cost two).
        Unlike ``fetch_metadata`` a failed part fails the whole call, so a
        caller that retries gets every part or none. Non-equity tickers
        only have a profile."""
        wanted = set(parts)
        if classify_asset_class(ticker) != "equity":
            if "profile" not in wanted:
                return CompanyData()
            return CompanyData(metadata=self._fetch_metadata_non_equity(ticker))
        bundle_parts: dict[str, Any] = {}
        statements: FinancialStatementsBundle | None = None
        holdings: tuple[FundHoldingRow, ...] = ()
        if wanted & {"profile", "statements", "fund_holdings"}:
            payload = self._get_json(f"/fundamentals/{ticker}")
            _check_free_tier(payload)
            if "profile" in wanted:
                bundle_parts.update(_profile_parts(ticker, payload))
            if "statements" in wanted:
                statements = parse_financial_statements_response(ticker, payload)
            if "fund_holdings" in wanted:
                holdings = tuple(parse_fund_holdings_from_fundamentals(ticker, payload))
        for part, endpoint in _PART_ENDPOINTS.items():
            if part in wanted and part != "profile":
                bundle_parts.update(endpoint.read(ticker, endpoint.ask(self, ticker)))
        return CompanyData(
            metadata=MetadataBundle(**bundle_parts), statements=statements, fund_holdings=holdings
        )

    def _fetch_metadata_non_equity(self, ticker: str) -> MetadataBundle:
        """Narrow metadata fetch for crypto / bond / commodity tickers.

        Only the ``/fundamentals`` endpoint is queried — it returns the
        per-class profile fields we model. Equity-shaped sub-fetches
        (dividends, splits, market cap history, insider transactions,
        analyst data, news, sentiments) are skipped because they don't
        apply to these classes; the source-of-truth principle is that
        the bundle field for an inapplicable surface stays at its
        default (``None`` / ``()``).

        Error semantics mirror the equity path's ``_try`` accounting:
        an ``EodhdFreeTierError`` on the sole endpoint is the steady
        state for free-tier users and produces an instrument-only
        profile row. Transport / JSON failures, however, are an outage
        — there's only one endpoint, so a transport failure here is
        the equivalent of "all endpoints failed" in the equity path.
        We surface those as ``EodhdAllEndpointsFailedError`` so the
        pipeline records the ticker in ``tickers_failed`` instead of
        silently incrementing ``tickers_ok`` with an empty profile.
        """
        asset_class = classify_asset_class(ticker)
        errors: dict[str, str] = {}
        payload = self._try(
            lambda: self._get_json(f"/fundamentals/{ticker}"),
            endpoint="fundamentals",
            ticker=ticker,
            errors=errors,
        )
        kind = errors.get("fundamentals")
        if kind is not None and kind != "free_tier":
            # Sole endpoint failed with a transport-class error — that's
            # an outage, not a steady-state empty bundle. Equity path
            # raises this when *all* endpoints fail; with a single
            # endpoint here, "all" and "the one" coincide.
            raise _all_failed([kind])(
                f"sole metadata endpoint /fundamentals failed for {ticker} "
                f"(non-equity, asset_class={asset_class})"
            )

        bundle_parts: dict[str, Any] = {
            "profile": TickerProfile(id=ticker, asset_class=asset_class),
        }
        if payload is None:
            return MetadataBundle(**bundle_parts)

        if asset_class == "crypto":
            row = parse_crypto_profile_response(ticker, payload)
            if row is not None:
                bundle_parts["crypto_profile"] = row
        elif asset_class == "bond":
            row = parse_bond_profile_response(ticker, payload)
            if row is not None:
                bundle_parts["bond_profile"] = row
        elif asset_class == "commodity":
            row = parse_commodity_contract_response(ticker, payload)
            if row is not None:
                bundle_parts["commodity_contract"] = row

        # Re-use the equity profile parser to enrich the instrument row
        # with whatever shared static fields EODHD happens to expose
        # (Name, CurrencyCode, Description). ``security_type`` is force-
        # cleared to None: the spec keeps it equity-only, and EODHD's
        # ``Type`` field is not orthogonal to ``asset_class`` — it
        # returns "Currency" / "FUND" / etc. for non-equity rows that
        # would otherwise leak into the equity sub-kind column.
        equity_profile = parse_profile_from_fundamentals(ticker, payload)
        if equity_profile is not None:
            bundle_parts["profile"] = equity_profile.model_copy(
                update={"asset_class": asset_class, "security_type": None}
            )

        return MetadataBundle(**bundle_parts)

    @property
    def key_fingerprint(self) -> str | None:
        return key_fingerprint(self._api_key)

    def _get_json(self, path: str, params: dict[str, str] | None = None) -> Any:
        return self._get(f"{self._base_url}{path}", params=params or {"fmt": "json"})

    def _try(self, fn, *, endpoint: str, ticker: str, errors: dict[str, str]):
        """Run ``fn`` and swallow *known-safe* error types so one blocked
        endpoint doesn't poison the rest of the metadata bundle. Only
        ``EodhdFreeTierError`` (subscription), ``requests.RequestException``
        (transport), JSON decode errors and error answers are suppressed — everything
        else (ValidationError, KeyError, AttributeError, TypeError) is a
        programming bug and propagates so tests can catch it.

        Records the failure kind in ``errors[endpoint]`` so the caller can
        distinguish "ticker had nothing to report on the free tier" from
        "we couldn't reach the vendor" — both produce ``None`` here, but
        only the latter should escalate to a full-fetch failure.
        """
        try:
            return fn()
        except EodhdFreeTierError as exc:
            errors[endpoint] = "free_tier"
            self._log.info(
                "eodhd.metadata.skipped_free_tier",
                ticker=ticker,
                endpoint=endpoint,
                reason=redact_secrets(str(exc), (self._api_key,)),
            )
            return None
        except (requests.RequestException, json.JSONDecodeError, EodhdErrorAnswer) as exc:
            errors[endpoint] = (
                "outage" if is_transient(exc) else "not_found" if _not_found(exc) else "refused"
            )
            self._log.warning(
                "eodhd.metadata.skipped_error",
                ticker=ticker,
                endpoint=endpoint,
                error=format_exception(exc, (self._api_key,)),
            )
            return None

    def _get(self, url: str, params: dict[str, str]) -> Any:
        """GET ``url`` and decode JSON, retrying only transient failures.

        Retried (with exponential backoff): connection errors, timeouts,
        HTTP 429 and 5xx, and a body that is not JSON (:func:`is_transient`).
        Everything else (other 4xx, programming errors) raises on the
        first attempt. 403 maps to
        :class:`EodhdFreeTierError` without retry.

        The API key rides in the query string, and ``requests`` embeds the
        full URL in its exception messages, so every exception leaving this
        method (and every log line it writes) is scrubbed of the key.
        """
        params = {**params, "api_token": self._api_key}
        secrets = (self._api_key,)
        endpoint = url[len(self._base_url) :] if url.startswith(self._base_url) else url
        for attempt in range(1, self._max_retries + 1):
            if self._meter is not None:
                # outside the try: a meter that stops the run is not a failed request
                self._meter.before_request(endpoint, self._costs.cost(endpoint))
            try:
                return self._get_once(url, params)
            except (EodhdFreeTierError, EodhdQuotaExceededError, KeyRefusedError) as exc:
                raise redact_exception(exc, secrets) from None
            except Exception as exc:
                redact_exception(exc, secrets)
                retry = is_transient(exc) and attempt < self._max_retries
                self._log.warning(
                    "eodhd.request.failed",
                    url=url,
                    attempt=attempt,
                    max_retries=self._max_retries,
                    retrying=retry,
                    error=format_exception(exc, secrets),
                )
                if not retry:
                    raise
                time.sleep(_retry_after(exc) or self._backoff * (2 ** (attempt - 1)))
        raise AssertionError("unreachable: max_retries must be >= 1")

    def _get_once(self, url: str, params: dict[str, str]) -> Any:
        response = self._session.get(url, params=params, timeout=self._timeout)
        if response.status_code == 401 or (
            response.status_code == 403 and _names_the_key(response.text)
        ):
            raise KeyRefusedError(
                f"HTTP {response.status_code}: {response.text.strip() or 'key refused'}",
                source_id=self.source_id,
                key_fingerprint=self.key_fingerprint,
            )
        # EODHD signals paid-only endpoints on the free tier with a 403 or a
        # plain-text error body — surface that as a domain error so the
        # pipeline can record it cleanly without retry churn.
        if response.status_code == 403:
            raise EodhdFreeTierError(response.text.strip() or "HTTP 403 Forbidden")
        if response.status_code == 402:
            raise EodhdQuotaExceededError(response.text.strip() or "HTTP 402 Payment Required")
        response.raise_for_status()
        try:
            payload = read_json_capped(
                response, self.answer_guard.max_answer_bytes, what=_endpoint_of(url)
            )
        except ValueError:
            text = response.text
            lowered = text.lower()
            if any(marker in lowered for marker in _FREE_TIER_MARKERS):
                raise EodhdFreeTierError(text.strip()) from None
            raise
        said = _error_in(payload)
        if said is not None:
            if any(marker in said.lower() for marker in _FREE_TIER_MARKERS):
                raise EodhdFreeTierError(said)
            raise EodhdErrorAnswer(f"{_endpoint_of(url)} answered with an error: {said}")
        return payload


def _not_found(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    return response is not None and response.status_code == 404


def _all_failed(kinds: Collection[str]) -> type[EodhdAllEndpointsFailedError]:
    """The error for a ticker with no endpoint answered: an outage only when
    every one of them was (a 404 on each is an unknown ticker)."""
    if all(kind == "outage" for kind in kinds):
        return EodhdUnreachableError
    return EodhdAllEndpointsFailedError


#: The keys of an answer that is only an error, and those that name it.
_ERROR_TEXT_KEYS = frozenset({"error", "errors", "message", "detail"})
_ERROR_ANSWER_KEYS = _ERROR_TEXT_KEYS | {"code", "status", "success"}


def _error_in(payload: Any) -> str | None:
    """What went wrong when ``payload`` holds an error and nothing else."""
    if not isinstance(payload, dict) or not payload.keys() <= _ERROR_ANSWER_KEYS:
        return None
    said = [str(payload[k]) for k in sorted(_ERROR_TEXT_KEYS & payload.keys()) if payload[k]]
    return "; ".join(said)[:200] or None


def _names_the_key(body: str) -> bool:
    """Whether a 403 body says the key was refused, not that the plan lacks
    the endpoint (the free-tier answer)."""
    lowered = body.lower()
    if any(marker in lowered for marker in _FREE_TIER_MARKERS):
        return False
    return any(marker in lowered for marker in _KEY_REFUSED_MARKERS)


def _endpoint_of(url: str) -> str:
    """The request path without the host, for messages (never the key)."""
    return url.split("/api", 1)[-1] or url


#: Longest wait a ``Retry-After`` header can ask for (a bad header must not
#: stall a run for hours).
_MAX_RETRY_AFTER_SECONDS = 120.0


def _retry_after(exc: BaseException) -> float | None:
    """Seconds a 429 answer's ``Retry-After`` header asks to wait."""
    if not isinstance(exc, requests.HTTPError) or exc.response is None:
        return None
    if exc.response.status_code != 429:
        return None
    headers = getattr(exc.response, "headers", None) or {}
    raw = headers.get("Retry-After")
    try:
        seconds = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None
    if seconds is None or seconds <= 0:
        return None
    return min(seconds, _MAX_RETRY_AFTER_SECONDS)
