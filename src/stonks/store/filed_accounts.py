"""A company's accounts from the figures it filed with the SEC alone
(REQ-LEAD-HIST-12): quarters, years, the last twelve months and basic ratios.

:func:`filed_accounts` takes the versions a reader may see
(:meth:`~stonks.store.pit.PointInTimeLake.get_filed_facts`) and nothing
else, so no value of the data vendor can get in. Every figure names the
filings it came from. What would mix two things is left out, never guessed:

- all amounts are in one currency, the one the company files most of its
  recent figures in. Another currency next to it is a translation;
- the last twelve months are the year, when it just ended, or four quarters
  in a row of one element. A company that changed the element it reports has
  no sum until four quarters carry the new one;
- a ratio needs both its figures, of the same twelve months and the balance
  at their end, and a positive figure to divide by.

Quarters the company did not print are worked out
(:mod:`stonks.store.filed_quarters`) and say so. Payments
(:data:`~stonks.store.statement_sources.OUTFLOWS`) are negative, as in the
lake's cash flow statement. Share counts are left out: a later report
restates them after a split.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

import pandas as pd

from stonks.store.filed_facts import as_filed_values
from stonks.store.filed_quarters import (
    MONEY_UNIT,
    OTHER_FILING,
    WORKED_OUT,
    with_worked_out_quarters,
)
from stonks.store.statement_sources import _ANNUAL_FORMS, _FLOW_DAYS, OUTFLOWS, _concept_rank

__all__ = [
    "RATIOS",
    "AccountFiling",
    "AccountPeriod",
    "AccountRatio",
    "FiledAccounts",
    "FiledFigure",
    "TrailingYear",
    "filed_accounts",
]

RatioName = Literal[
    "gross_margin",
    "operating_margin",
    "net_margin",
    "free_cash_flow_margin",
    "return_on_equity",
    "return_on_assets",
    "current_ratio",
    "liabilities_to_assets",
    "long_term_debt_to_equity",
]
#: Each ratio: what is divided (several lines are added) by what.
RATIOS: dict[RatioName, tuple[tuple[str, ...], str]] = {
    "gross_margin": (("gross_profit",), "revenue"),
    "operating_margin": (("operating_income",), "revenue"),
    "net_margin": (("net_income",), "revenue"),
    # the payment is negative, so adding it takes it off
    "free_cash_flow_margin": (("operating_cash_flow", "capital_expenditures"), "revenue"),
    "return_on_equity": (("net_income",), "total_stockholder_equity"),
    "return_on_assets": (("net_income",), "total_assets"),
    "current_ratio": (("current_assets",), "current_liabilities"),
    "liabilities_to_assets": (("total_liabilities",), "total_assets"),
    "long_term_debt_to_equity": (("long_term_debt",), "total_stockholder_equity"),
}

#: The currency is the one of the figures of this many days before the newest.
_RECENT_DAYS = 730
#: A quarter starts at most this many days from the end of the one before.
_GAP_DAYS = 7


@dataclass(frozen=True)
class FiledFigure:
    value: float
    #: What ``value`` is in, for a figure per share too.
    currency: str
    #: The accession numbers of the filings it came from, the newest first.
    filings: list[str]
    #: Whether Stonks worked it out from other filed figures: a quarter from
    #: longer spans, or a sum of four quarters. Else the filing prints it.
    worked_out: bool = False


@dataclass(frozen=True)
class AccountFiling:
    """One filing the figures name."""

    accession_number: str
    issuer_cik: str
    form: str
    filing_date: date


@dataclass(frozen=True)
class AccountPeriod:
    period_end: date
    #: The day the last filing behind these figures was filed.
    filing_date: date
    figures: dict[str, FiledFigure]


@dataclass(frozen=True)
class AccountRatio:
    ratio: float
    #: The lines it is worked out from.
    lines: list[str]
    filings: list[str]


@dataclass(frozen=True)
class TrailingYear(AccountPeriod):
    """The twelve months to ``period_end``, with the balance on that day."""

    ratios: dict[RatioName, AccountRatio]


@dataclass(frozen=True)
class FiledAccounts:
    currency: str | None
    #: Newest first.
    quarters: list[AccountPeriod]
    years: list[AccountPeriod]
    trailing_year: TrailingYear | None
    #: Every filing the figures above name, newest first.
    filings: list[AccountFiling]


def filed_accounts(facts: pd.DataFrame, *, quarters: int = 8, years: int = 5) -> FiledAccounts:
    """The accounts of one company from ``facts``, the versions of its filed
    figures known to the reader: at most the newest ``quarters`` and
    ``years``."""
    currency = _currency(facts)
    if currency is None:
        return FiledAccounts(None, [], [], None, [])
    figures = _figures(facts, currency)
    quarterly = _periods(figures, "Q")
    yearly = _periods(figures, "A")
    trailing = _trailing_year(figures)
    shown_quarters, shown_years = quarterly[:quarters], yearly[:years]
    named = [*shown_quarters, *shown_years, *([trailing] if trailing else [])]
    return FiledAccounts(
        currency=currency,
        quarters=shown_quarters,
        years=shown_years,
        trailing_year=trailing,
        filings=_filings(facts, (f for p in named for f in p.figures.values())),
    )


def _currency(facts: pd.DataFrame) -> str | None:
    if facts.empty:
        return None
    money = facts.loc[facts["unit"].astype(str).str.fullmatch(MONEY_UNIT.strip("^$"))]
    if money.empty:
        return None
    ends = pd.to_datetime(money["period_end"])
    recent = money.loc[ends >= ends.max() - pd.Timedelta(days=_RECENT_DAYS)]
    lines = recent.drop_duplicates(["unit", "concept", "period_start", "period_end"])
    count, every = lines["unit"].value_counts(), money["unit"].value_counts()
    return str(max(sorted(count.index), key=lambda u: (count[u], every[u])))


def _figures(facts: pd.DataFrame, currency: str) -> pd.DataFrame:
    """The latest version of each figure in ``currency``, one row for each
    frequency it counts for (``A``, ``Q``), the element that wins a line
    first. A balance counts for both."""
    mine = pd.DataFrame(facts.loc[facts["unit"].isin([currency, f"{currency}/shares"])])
    latest = as_filed_values(with_worked_out_quarters(mine))
    latest = pd.DataFrame(latest.loc[latest["value"].notna()])
    start, end = pd.to_datetime(latest["period_start"]), pd.to_datetime(latest["period_end"])
    days = (end - start).dt.days + 1
    annual = mine.loc[mine["form"].str.upper().str.startswith(_ANNUAL_FORMS), "period_end"]
    paid = latest["line_item"].isin(sorted(OUTFLOWS))
    ranks = _concept_rank()
    latest = latest.assign(
        value=latest["value"].astype(float).where(~paid, -latest["value"].astype(float)),
        balance=start.isna(),
        rank=[ranks.get(str(c), 99) for c in latest["concept"]],
    )
    parts = []
    for frequency, (low, high) in _FLOW_DAYS.items():
        fits = start.isna() | days.between(low, high)
        if frequency == "A":
            fits &= latest["period_end"].isin(list(set(annual)))
        parts.append(latest.loc[fits].assign(frequency=frequency))
    # of two figures for one line and day, the printed one, then the last known
    return pd.concat(parts, ignore_index=True).sort_values(
        ["rank", WORKED_OUT, "known_at", "accession_number"],
        ascending=[True, True, False, False],
        kind="stable",
    )


def _figure(row: Mapping[Any, Any]) -> FiledFigure:
    filings = [str(row["accession_number"])]
    if row[WORKED_OUT] and row[OTHER_FILING] not in filings:
        filings.append(str(row[OTHER_FILING]))
    currency = str(row["unit"]).partition("/")[0]
    return FiledFigure(float(row["value"]), currency, filings, bool(row[WORKED_OUT]))


def _periods(figures: pd.DataFrame, frequency: str) -> list[AccountPeriod]:
    """The periods of ``frequency`` with a flow of their own, newest first,
    each line from its most common element."""
    rows = figures.loc[figures["frequency"] == frequency]
    own = set(rows.loc[~rows["balance"], "period_end"])
    rows = rows.loc[rows["period_end"].isin(own)].drop_duplicates(["period_end", "line_item"])
    return [
        AccountPeriod(
            period_end=end,
            filing_date=max(group["filing_date"]),
            figures={str(r["line_item"]): _figure(r) for r in group.to_dict("records")},
        )
        for end, group in sorted(rows.groupby("period_end"), key=lambda g: g[0], reverse=True)
    ]


def _trailing_year(figures: pd.DataFrame) -> TrailingYear | None:
    flows = figures.loc[~figures["balance"]]
    if flows.empty:
        return None
    end: date = max(flows["period_end"])
    found: dict[str, FiledFigure] = {}
    filed: list[date] = []
    at_end = figures.loc[
        (figures["period_end"] == end) & ((figures["frequency"] == "A") | figures["balance"])
    ].drop_duplicates("line_item")
    for row in at_end.to_dict("records"):
        found[str(row["line_item"])] = _figure(row)
        filed.append(row["filing_date"])
    quarterly = flows.loc[(flows["frequency"] == "Q") & ~flows["unit"].str.contains("/")]
    for item, rows in quarterly.groupby("line_item", sort=True):
        if item in found:
            continue
        # one element of one company at a time, the most common first
        for _, series in rows.groupby(["rank", "issuer_cik"], sort=True):
            four = _four_quarters(series.to_dict("records"), end)
            if four:
                names = [n for q in four for n in _figure(q).filings]
                total = sum(float(q["value"]) for q in four)
                currency = str(four[0]["unit"])
                found[str(item)] = FiledFigure(total, currency, list(dict.fromkeys(names)), True)
                filed.extend(q["filing_date"] for q in four)
                break
    if not any(item in found for item in flows["line_item"]):
        return None
    return TrailingYear(end, max(filed), found, _ratios(found))


def _four_quarters(rows: list[dict[Any, Any]], end: date) -> list[dict[Any, Any]]:
    """The four quarters in a row that end on ``end``, newest first, or none."""
    by_end: dict[date, dict[Any, Any]] = {}
    for row in rows:
        by_end.setdefault(row["period_end"], row)
    out: list[dict[Any, Any]] = []
    quarter = by_end.get(end)
    while quarter is not None:
        out.append(quarter)
        if len(out) == 4:
            return out
        before = quarter["period_start"] - timedelta(days=1)
        near = [e for e in by_end if abs((e - before).days) <= _GAP_DAYS]
        quarter = by_end[min(near, key=lambda e: abs((e - before).days))] if near else None
    return []


def _ratios(figures: Mapping[str, FiledFigure]) -> dict[RatioName, AccountRatio]:
    out: dict[RatioName, AccountRatio] = {}
    for name, (over, under) in RATIOS.items():
        lines = [*over, under]
        if any(line not in figures for line in lines) or figures[under].value <= 0:
            continue
        out[name] = AccountRatio(
            ratio=sum(figures[line].value for line in over) / figures[under].value,
            lines=lines,
            filings=list(dict.fromkeys(n for line in lines for n in figures[line].filings)),
        )
    return out


def _filings(facts: pd.DataFrame, figures: Iterable[FiledFigure]) -> list[AccountFiling]:
    named = {n for f in figures for n in f.filings}
    rows = facts.loc[facts["accession_number"].isin(sorted(named))].drop_duplicates(
        "accession_number"
    )
    out = [
        AccountFiling(
            accession_number=str(r["accession_number"]),
            issuer_cik=str(r["issuer_cik"]),
            form=str(r["form"]),
            filing_date=r["filing_date"],
        )
        for r in rows.to_dict("records")
    ]
    return sorted(out, key=lambda f: (f.filing_date, f.accession_number), reverse=True)
