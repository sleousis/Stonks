"""The filing review (REQ-LEAD-HIST-16).

The load check (REQ-LEAD-HIST-10) compares stored as-filed figures with the
SEC's own data sets, which come from the same filings, so it proves the
loading and not the data. This review asks a person:

- :func:`draw_filings` picks filings at random from ``filed_fact_versions``,
  a set number of them later corrected, and five figures of each as that
  filing reported them, with a link to the filing on EDGAR. In a corrected
  filing the corrected figures come first.
- A person opens each filing, reads the figure from the document and fills
  in ``document_value`` (a CSV sheet works).
- :func:`score_review` tallies the sheet: at least 148 of 150 must match.
- :func:`vendor_difference` reports what share of as-filed values (the
  first version of each figure) differ from the data vendor's current
  figures in the statement tables. That share is the real gain over a
  source that fills values back. If it is small, the report says so.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from stonks.production.sample_check import compare_statement_values

__all__ = [
    "ReviewScore",
    "VendorDifference",
    "draw_filings",
    "filing_url",
    "sample_vendor_difference",
    "score_review",
    "vendor_difference",
]

#: The figure key inside one company (``filed_fact_versions``).
_FIGURE = ["issuer_cik", "concept", "unit", "period_start", "period_end"]
#: The columns of a review sheet, in order.
SHEET_COLUMNS = [
    "ticker",
    "issuer_cik",
    "form",
    "accession_number",
    "filing_date",
    "corrected",
    "line_item",
    "concept",
    "unit",
    "period_start",
    "period_end",
    "value",
    "later_value",
    "document_url",
    "document_value",
]


def filing_url(issuer_cik: str, accession_number: str) -> str:
    """The filing's index page on EDGAR."""
    cik = int(str(issuer_cik).lstrip("0") or "0")
    return (
        f"https://www.sec.gov/Archives/edgar/data/{cik}/"
        f"{accession_number.replace('-', '')}/{accession_number}-index.htm"
    )


def _with_later(versions: pd.DataFrame) -> pd.DataFrame:
    """Each version with the value of the figure's next version, if any."""
    ordered = versions.sort_values(["known_at", "accession_number"], kind="stable").copy()
    ordered["later_value"] = ordered.groupby(_FIGURE, dropna=False)["value"].shift(-1)
    ordered["corrected"] = ordered["later_value"].notna() & (
        ordered["later_value"] != ordered["value"]
    )
    return ordered


def draw_filings(
    versions: pd.DataFrame,
    *,
    filings: int = 30,
    corrected: int = 10,
    figures: int = 5,
    rng: random.Random,
) -> pd.DataFrame:
    """A review sheet: ``filings`` filings at random, ``corrected`` of them
    with a figure a later filing changed, and up to ``figures`` figures of
    each as that filing reported them. Filings with fewer figures than that
    are drawn only when too few have them all, so a draw of 30 filings gives
    the 150 figures the tally needs. ``document_value`` is left empty for
    the person. Raises ``ValueError`` when the lake holds too few."""
    if corrected > filings:
        raise ValueError("corrected filings cannot outnumber the filings drawn")
    marked = _with_later(versions)
    by_filing: dict[str, bool] = {
        str(acc): bool(flag)
        for acc, flag in marked.groupby("accession_number")["corrected"].any().items()
    }
    sizes = marked["accession_number"].value_counts().to_dict()
    fixed = sorted(acc for acc, flag in by_filing.items() if flag)
    clean = sorted(acc for acc, flag in by_filing.items() if not flag)
    whole_fixed = [acc for acc in fixed if sizes[acc] >= figures]
    whole_clean = [acc for acc in clean if sizes[acc] >= figures]
    if len(fixed) < corrected:
        raise ValueError(f"only {len(fixed)} corrected filings are stored, {corrected} asked")
    if len(clean) < filings - corrected:
        raise ValueError(f"only {len(clean)} filings without a correction are stored")
    picked = rng.sample(whole_fixed if len(whole_fixed) >= corrected else fixed, corrected)
    rest = filings - corrected
    picked += rng.sample(whole_clean if len(whole_clean) >= rest else clean, rest)
    rows: list[pd.DataFrame] = []
    for accession in picked:
        own = marked[marked["accession_number"] == accession]
        order = list(own.index)
        rng.shuffle(order)
        own = own.loc[order].sort_values("corrected", ascending=False, kind="stable")
        rows.append(own.head(figures))
    sheet = pd.concat(rows, ignore_index=True)
    sheet["corrected"] = sheet["accession_number"].isin(fixed)
    sheet["document_url"] = [
        filing_url(c, a)
        for c, a in zip(sheet["issuer_cik"], sheet["accession_number"], strict=True)
    ]
    sheet["document_value"] = pd.Series([None] * len(sheet), dtype="float64")
    for column in SHEET_COLUMNS:
        if column not in sheet:
            sheet[column] = None
    return pd.DataFrame(sheet[SHEET_COLUMNS])


@dataclass(frozen=True)
class ReviewScore:
    required: int
    allowed_misses: int
    #: Figures a person has read from the documents.
    checked: int
    matched: int
    misses: list[dict[str, Any]] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return self.checked >= self.required

    @property
    def passed(self) -> bool:
        return self.complete and self.matched >= self.required - self.allowed_misses

    def to_dict(self) -> dict[str, Any]:
        return {
            "required": self.required,
            "allowed_misses": self.allowed_misses,
            "checked": self.checked,
            "matched": self.matched,
            "complete": self.complete,
            "passed": self.passed,
            "misses": self.misses,
        }


def score_review(
    sheet: pd.DataFrame,
    *,
    required: int = 150,
    allowed_misses: int = 2,
    tolerance: float = 0.005,
) -> ReviewScore:
    """Tally a filled sheet: a figure matches when the stored value is
    within ``tolerance`` of the one read from the document. Passes when at
    least ``required`` figures were read and at most ``allowed_misses`` of
    them differ. Raises ``ValueError`` when the sheet lacks a column the
    tally reads."""
    needed = ["ticker", "accession_number", "line_item", "period_end", "value", "document_value"]
    missing = [column for column in needed if column not in sheet.columns]
    if missing:
        raise ValueError(f"the review sheet has no {', '.join(missing)} column")
    readings = pd.Series(pd.to_numeric(sheet["document_value"], errors="coerce"))
    read = pd.DataFrame(sheet[readings.notna()])
    matched = 0
    misses: list[dict[str, Any]] = []
    for row in read.to_dict(orient="records"):
        stored, seen = float(row["value"]), float(row["document_value"])
        if abs(stored - seen) <= tolerance * max(abs(seen), 1e-9):
            matched += 1
            continue
        misses.append(
            {
                "ticker": row["ticker"],
                "accession_number": row["accession_number"],
                "line_item": row["line_item"],
                "period_end": str(row["period_end"]),
                "stored": stored,
                "document": seen,
            }
        )
    return ReviewScore(required, allowed_misses, len(read), matched, misses)


@dataclass(frozen=True)
class VendorDifference:
    #: As-filed values the vendor also reports.
    compared: int
    #: Those the vendor now reports otherwise.
    differ: int
    companies: int

    @property
    def share(self) -> float | None:
        return self.differ / self.compared if self.compared else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "compared": self.compared,
            "differ": self.differ,
            "companies": self.companies,
            "share": self.share,
        }


def vendor_difference(
    versions: pd.DataFrame, vendor_values: pd.DataFrame, *, tolerance: float = 0.001
) -> VendorDifference:
    """The vendor's current statement values (``ticker``, ``frequency``,
    ``period_end``, ``line_item``, ``value``) against the first filed
    version of each figure: how many of the values both hold differ by
    more than ``tolerance`` (0.1%, above rounding to thousands, below most
    corrections)."""
    first = pd.DataFrame(versions[versions["version"] == 1]) if "version" in versions else versions
    half = compare_statement_values(vendor_values, first, tolerance=tolerance)
    companies = len(set(vendor_values["ticker"]))
    return VendorDifference(half.compared, half.compared - half.matched, companies)


def sample_vendor_difference(lake: Any, versions: pd.DataFrame) -> VendorDifference:
    """:func:`vendor_difference` for the companies ``versions`` covers."""
    covered = sorted({str(t) for t in versions["ticker"]}) if len(versions) else []
    return vendor_difference(versions, vendor_statement_values(lake, covered))


def vendor_statement_values(lake: Any, tickers: list[str]) -> pd.DataFrame:
    """Every stored statement value of ``tickers`` in the line items the
    SEC figures name, one row per value."""
    from stonks.ingest.sources.sec_facts import LINE_ITEMS
    from stonks.production.sample_check import STATEMENTS

    frames: list[pd.DataFrame] = []
    for table in STATEMENTS:
        columns = set(lake.sql(f"SELECT * FROM {table} LIMIT 0").columns)
        items = sorted(set(LINE_ITEMS) & columns)
        if not items or not tickers:
            continue
        rows = lake.sql(
            f"SELECT ticker, frequency, period_end, {', '.join(items)} FROM {table}"
            " WHERE ticker = ANY(?)",
            [tickers],
        )
        long = rows.melt(
            id_vars=["ticker", "frequency", "period_end"],
            value_vars=items,
            var_name="line_item",
            value_name="value",
        ).dropna(subset=["value"])
        long.insert(1, "statement", table)
        frames.append(long)
    if not frames:
        return pd.DataFrame(
            columns=["ticker", "statement", "frequency", "period_end", "line_item", "value"]
        )
    return pd.concat(frames, ignore_index=True)
