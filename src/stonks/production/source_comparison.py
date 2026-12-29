"""The written comparison a paid statement source needs before it is added
(REQ-LEAD-HIST-15).

Nothing here buys or recommends a source. A trial or sample export of the
candidate is compared with what Stonks already holds for the same companies
and years, and a person adds what only a person can read: the price and what
the licence allows a family install.

- :func:`compare_candidate` counts, per value (company, quarter or year,
  line item): what only the candidate has, what it lacks, how many values it
  dates that are stored without a filing date, and how often it and the
  present vendor agree with the value as first filed with the SEC.
- :class:`SourceComparison` is the record, kept as
  ``ingest/sources/comparisons/<source_id>.json``. It holds counts and the
  terms, never the vendor's values.
- :func:`comparison_gaps` says in words what a record still lacks.
  :func:`require_comparison` refuses a source that says it is paid
  (``DataSource.statement_terms``) without a complete record, so
  :func:`stonks.ingest.sources.registry.build_source` cannot return it.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from stonks.production.sample_check import compare_statement_values

__all__ = [
    "CANDIDATE_COLUMNS",
    "ComparisonCounts",
    "SourceComparison",
    "SourceTerms",
    "compare_candidate",
    "comparison_gaps",
    "render_comparison",
    "require_comparison",
]

MIN_COMPANIES = 100
MIN_YEARS = 10
RECORDS = Path(__file__).resolve().parents[1] / "ingest" / "sources" / "comparisons"
#: The columns a candidate's export needs. ``known_on`` may be empty.
CANDIDATE_COLUMNS = ("ticker", "frequency", "period_end", "line_item", "value", "known_on")
#: A first report later than this after the period is not one made then.
_TIMELY = timedelta(days=200)

FamilyUse = Literal["allowed", "not_allowed", "unclear"]


class ComparisonCounts(BaseModel):
    model_config = ConfigDict(frozen=True)

    companies: int
    first_year: int | None
    last_year: int | None
    #: Values stored now, from the SEC or the present vendor.
    held_now: int
    #: Values the candidate reports.
    candidate: int
    #: Values only the candidate has.
    only_candidate: int
    #: Stored values the candidate lacks.
    missing: int
    #: Values stored without a filing's date that the candidate dates.
    newly_dated: int
    #: Agreement with the value as first filed, on the values both hold.
    candidate_checked: int
    candidate_agrees: int
    vendor_checked: int
    vendor_agrees: int

    @property
    def years(self) -> int:
        if self.first_year is None or self.last_year is None:
            return 0
        return self.last_year - self.first_year + 1


class SourceTerms(BaseModel):
    """What a person read on the vendor's own pages or in its answer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    price: float = Field(ge=0.0, allow_inf_nan=False)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    per: Literal["month", "year", "once"]
    #: Whether the licence lets one family's install serve its members.
    family_install: FamilyUse
    #: The licence in one or two plain sentences.
    licence: str = Field(min_length=20)
    #: The page or letter it was read in.
    read_in: str = Field(min_length=5)
    read_on: date


class SourceComparison(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    compared_on: date
    counts: ComparisonCounts
    terms: SourceTerms


def _keys(frame: pd.DataFrame) -> set[tuple[str, str, str, str]]:
    """Values by company, length, month and line item. Two sources may date
    one fiscal period a few days apart (3 January and 31 December), so the
    month is that of the day a week before the period's end."""
    if frame.empty:
        return set()
    ends = pd.to_datetime(frame["period_end"]) - pd.Timedelta(days=7)
    months = ends.dt.strftime("%Y-%m")
    return set(
        zip(
            frame["ticker"].astype(str),
            frame["frequency"].astype(str),
            months,
            frame["line_item"].astype(str),
            strict=True,
        )
    )


def _filed_values(facts: pd.DataFrame) -> pd.DataFrame:
    """First filed versions as statement values with a length: a quarter,
    a year, or both for a figure at one day."""
    if facts.empty:
        return pd.DataFrame(columns=["ticker", "frequency", "period_end", "line_item"])
    first = facts[facts["version"] == 1] if "version" in facts else facts
    ends = pd.to_datetime(first["period_end"])
    days = pd.Series(ends - pd.to_datetime(first["period_start"])).dt.days
    parts = []
    for frequency, mask in (
        ("Q", days.isna() | days.between(75, 105)),
        ("A", days.isna() | days.between(345, 380)),
    ):
        part = first.loc[mask, ["ticker", "period_end", "line_item"]].copy()
        parts.append(part.assign(frequency=frequency))
    return pd.concat(parts, ignore_index=True)


def compare_candidate(
    candidate: pd.DataFrame,
    vendor_values: pd.DataFrame,
    facts: pd.DataFrame,
    *,
    tickers: list[str],
    first_year: int,
    last_year: int,
) -> ComparisonCounts:
    """Count the gain (module doc) for ``tickers`` in the years given.
    ``vendor_values`` are the stored statements in long form and ``facts``
    the filed versions. Raises ``ValueError`` when the export lacks a
    column or names an unknown frequency."""
    lacking = [c for c in CANDIDATE_COLUMNS if c != "known_on" and c not in candidate.columns]
    if lacking:
        raise ValueError(f"the candidate's file has no {', '.join(lacking)} column")
    if not set(candidate["frequency"].dropna()) <= {"Q", "A"}:
        raise ValueError("frequency is Q for a quarter or A for a year")

    def inside(frame: pd.DataFrame) -> pd.DataFrame:
        if frame.empty:
            return frame
        year = pd.to_datetime(frame["period_end"]).dt.year
        kept = frame["ticker"].isin(tickers) & year.between(first_year, last_year)
        return pd.DataFrame(frame[kept])

    theirs = inside(candidate.dropna(subset=["ticker", "period_end", "line_item", "value"]))
    ours, filed = inside(vendor_values), inside(facts)
    dated_here = _keys(_filed_values(filed))
    have = _keys(theirs)
    # a filed figure at one day serves a quarter and a year, so it counts
    # only where the candidate has one of that length
    spans = pd.DataFrame(filed[filed["period_start"].notna()]) if len(filed) else filed
    held = _keys(ours) | _keys(_filed_values(spans)) | (dated_here & have)
    timely = theirs.iloc[0:0]
    if "known_on" in theirs.columns:
        known = pd.to_datetime(theirs["known_on"], errors="coerce")
        lag = known - pd.to_datetime(theirs["period_end"])
        timely = pd.DataFrame(theirs[(lag >= pd.Timedelta(0)) & (lag <= _TIMELY)])
    first = pd.DataFrame(filed[filed["version"] == 1]) if "version" in filed else filed
    theirs_vs = compare_statement_values(theirs, first)
    ours_vs = compare_statement_values(ours, first)
    years = [d.year for d in pd.to_datetime(theirs["period_end"])]
    return ComparisonCounts(
        companies=int(theirs["ticker"].nunique()),
        first_year=min(years) if len(years) else None,
        last_year=max(years) if len(years) else None,
        held_now=len(held),
        candidate=len(have),
        only_candidate=len(have - held),
        missing=len(held - have),
        newly_dated=len((_keys(timely) & held) - dated_here),
        candidate_checked=theirs_vs.compared,
        candidate_agrees=theirs_vs.matched,
        vendor_checked=ours_vs.compared,
        vendor_agrees=ours_vs.matched,
    )


def comparison_gaps(record: SourceComparison) -> list[str]:
    """What keeps ``record`` from allowing its source, in words."""
    counts, gaps = record.counts, []
    if counts.companies < MIN_COMPANIES:
        gaps.append(f"it compares {counts.companies} companies, {MIN_COMPANIES} are needed")
    if counts.years < MIN_YEARS:
        gaps.append(f"it covers {counts.years} years, {MIN_YEARS} are needed")
    if record.terms.family_install != "allowed":
        gaps.append("the licence does not clearly allow a family install")
    return gaps


def require_comparison(source_id: str, terms: str, *, records: Path = RECORDS) -> None:
    """Refuse a paid statement source without a complete record. Raises
    ``ValueError``. A source on other terms passes."""
    if terms != "paid":
        return
    path = records / f"{source_id}.json"
    if not path.is_file():
        raise ValueError(
            f"{source_id} is a paid statement source with no written comparison: run"
            " stonks audit source-compare and keep its record"
        )
    record = SourceComparison.model_validate_json(path.read_text(encoding="utf-8"))
    gaps = comparison_gaps(record)
    if record.source_id != source_id:
        gaps.append(f"it is the record of {record.source_id}")
    if gaps:
        raise ValueError(f"the comparison of {source_id} is not enough: {', '.join(gaps)}")


def _share(part: int, whole: int) -> str:
    return f"{part:,} of {whole:,} ({part / whole:.1%})" if whole else "nothing to compare"


def render_comparison(record: SourceComparison) -> str:
    """The comparison in words, one line per fact."""
    c, t = record.counts, record.terms
    family = {
        "allowed": "a family install is allowed",
        "not_allowed": "a family install is not allowed",
        "unclear": "the licence does not say whether a family install is allowed",
    }[t.family_install]
    lines = [
        f"{record.source_id}: {c.companies} companies, {c.first_year} to {c.last_year}",
        f"values stored now: {c.held_now:,}",
        f"gain: {c.only_candidate:,} values only it has, {c.newly_dated:,} stored values it dates",
        f"loss: {c.missing:,} stored values it lacks",
        f"agrees with the first filing: {_share(c.candidate_agrees, c.candidate_checked)}",
        f"the present vendor agrees: {_share(c.vendor_agrees, c.vendor_checked)}",
        f"price: {t.price:,.2f} {t.currency} " + ("once" if t.per == "once" else f"a {t.per}"),
        f"licence: {family}. {t.licence} (read in {t.read_in} on {t.read_on})",
    ]
    gaps = comparison_gaps(record)
    lines.append("this record is complete" if not gaps else "not enough yet: " + ", ".join(gaps))
    return "\n".join(lines)


def candidate_frame(path: Path) -> pd.DataFrame:
    """A candidate's export (CSV) with its ticker and labels as text."""
    frame = pd.read_csv(path, dtype={"ticker": str, "frequency": str, "line_item": str})
    return pd.DataFrame(frame)
