"""The quarters a company's filings hold without printing them
(REQ-LEAD-HIST-12).

A quarterly report prints cash flows from the start of the year, never of
the quarter alone, and nobody files a report for the fourth quarter. Both
follow from what is filed: nine months less six is the third quarter, the
year less nine months the fourth. :func:`with_worked_out_quarters` adds
those quarters to the figures as filed (``filed_fact_versions``), as rows
of the same shape, so every reader of the figures finds them.

What keeps a worked-out quarter honest:

- both inputs are the same element, in the same currency, from the same
  start, of the same company. A figure per share or a count is never
  subtracted;
- it is known when the last of its two inputs was, and names that filing
  (P12). ``other_accession_number`` names the other one;
- a quarter the company printed itself wins from the moment it is known;
- a correction of only one input says nothing about the other: the two no
  longer stand on the same basis (a sold business taken out of the year, not
  yet out of the nine months). The quarter then has no value until the other
  is corrected too, so it has one only while both were corrected equally
  often. The added row says so with an empty value.

:func:`worked_out_sql` is the same rule as a query for many names at once.
Nothing is stored: a quarter is worked out from the versions a reader has.
"""

from __future__ import annotations

from collections.abc import Hashable
from typing import Any

import numpy as np
import pandas as pd

__all__ = [
    "MONEY_UNIT",
    "OTHER_FILING",
    "QUARTER_DAYS",
    "WORKED_OUT",
    "with_worked_out_quarters",
    "worked_out_sql",
]

#: How many days a quarter has, 52 and 53 week years included.
QUARTER_DAYS = (70, 110)
#: The longest span a quarter is worked out from: a year.
_YEAR_DAYS = 400
#: A unit that adds up over time: a currency, not a figure per share.
MONEY_UNIT = "^[A-Z]{3}$"
#: The added columns: whether a row was worked out, and the accession number
#: of the input that was known first.
WORKED_OUT = "worked_out"
OTHER_FILING = "other_accession_number"
#: What two figures must share to be subtracted, next to their start.
_SERIES = ["ticker", "issuer_cik", "concept", "unit"]


def with_worked_out_quarters(facts: pd.DataFrame) -> pd.DataFrame:
    """``facts`` (versions of filed figures,
    :meth:`~stonks.store.lake.DuckDBLake.get_filed_facts`) with every
    version of each quarter that follows from them, oldest known first. An
    empty ``value`` ends the version before it: from then on the quarter
    cannot be worked out. A worked-out row has no ``form``."""
    out = facts.assign(**{WORKED_OUT: False, OTHER_FILING: None})
    rows = _worked_out(facts) if len(facts) else []
    if not rows:
        return out
    added = pd.DataFrame(rows).reindex(columns=out.columns)
    for column in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[column]):
            added[column] = added[column].astype(out[column].dtype)
    both = pd.concat([out, added], ignore_index=True)
    return both.sort_values(["known_at", "accession_number"], kind="stable").reset_index(drop=True)


def _worked_out(facts: pd.DataFrame) -> list[dict[str, Any]]:
    flows = facts.loc[
        facts["unit"].astype(str).str.fullmatch(MONEY_UNIT.strip("^$")).to_numpy(dtype=bool)
        & facts["period_start"].notna().to_numpy()
    ]
    flows = flows.sort_values(["known_at", "accession_number"], kind="stable")
    figures = flows[[*_SERIES, "period_start", "period_end"]].copy()
    for column in ("period_start", "period_end"):
        figures[column] = (
            pd.to_datetime(figures[column]).to_numpy(dtype="datetime64[D]").astype(int)
        )
    figures["at"] = np.arange(len(figures))
    spans = figures.groupby([*_SERIES, "period_start", "period_end"], sort=False)["at"].agg(list)
    spans = spans.reset_index()
    spans["days"] = spans["period_end"] - spans["period_start"] + 1
    low, high = QUARTER_DAYS
    pairs = spans[spans["days"] <= _YEAR_DAYS].merge(
        spans[spans["days"] >= low], on=[*_SERIES, "period_start"], suffixes=("", "_short")
    )
    left = pairs["period_end"] - pairs["period_end_short"]
    pairs = pairs[(left >= low) & (left <= high)]
    if pairs.empty:
        return []
    printed = {
        tuple(key): list(group)
        for key, group in spans[spans["days"].between(low, high)].groupby(
            [*_SERIES, "period_end"], sort=False
        )["at"]
    }
    records = flows.to_dict("records")
    rows: list[dict[str, Any]] = []
    for pair in pairs.to_dict("records"):
        key: tuple[Hashable, ...] = (*(pair[c] for c in _SERIES), pair["period_end"])
        own = [records[i] for found in printed.get(key, []) for i in found]
        rows.extend(
            _versions([records[i] for i in pair["at"]], [records[i] for i in pair["at_short"]], own)
        )
    return rows


def _versions(
    long: list[dict[str, Any]], short: list[dict[str, Any]], printed: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Each version of ``long`` less ``short``, both oldest known first,
    until the quarter was ``printed``."""
    until = min((r["known_at"] for r in printed), default=None)
    met = max(long[0]["known_at"], short[0]["known_at"])
    start = (pd.Timestamp(short[0]["period_end"]) + pd.Timedelta(days=1)).date()
    if printed:  # the same figure, so that the printed one takes its place
        start = min(printed, key=lambda r: r["known_at"])["period_start"]
    out: list[dict[str, Any]] = []
    for at in sorted({r["known_at"] for r in (*long, *short)}):
        if at < met:
            continue
        if until is not None and at >= until:
            break
        whole = [r for r in long if r["known_at"] <= at][-1]
        part = [r for r in short if r["known_at"] <= at][-1]
        same_basis = _corrections(long, met, at) == _corrections(short, met, at)
        value = float(whole["value"]) - float(part["value"]) if same_basis else np.nan
        last, other = (whole, part) if _known(whole) >= _known(part) else (part, whole)
        out.append(
            {
                **last,
                "period_start": start,
                "period_end": whole["period_end"],
                "fiscal_year": whole.get("fiscal_year"),
                "fiscal_period": None,
                "form": "",
                "filing_date": max(whole["filing_date"], part["filing_date"]),
                "value": value,
                "version": len(out) + 1,
                WORKED_OUT: True,
                OTHER_FILING: other["accession_number"],
            }
        )
    return out


def _corrections(versions: list[dict[str, Any]], met: Any, at: Any) -> int:
    """How many corrections came after both inputs had ``met``, up to ``at``."""
    return sum(met < r["known_at"] <= at for r in versions)


def _known(row: dict[str, Any]) -> tuple[Any, bool]:
    """When a row was known. Of two at one moment the one known by its day
    only is the later: an hour of that day may not be enough for it."""
    return row["known_at"], row["known_at_basis"] == "filing_date"


def worked_out_sql(versions: str) -> str:
    """The worked-out quarters that follow from the relation ``versions``
    (rows of ``filed_fact_versions`` a reader may see), each in the version
    known last, as a DuckDB query with the columns ``ticker, line_item,
    concept, period_start, period_end, value, accession_number,
    filing_date``. A quarter without a value has no row."""
    low, high = QUARTER_DAYS
    series = "ticker, issuer_cik, concept, unit"
    return f"""
        WITH flows AS (
            SELECT *, date_diff('day', period_start, period_end) + 1 AS days FROM {versions}
             WHERE period_start IS NOT NULL AND regexp_matches(unit, '{MONEY_UNIT}')
        ),
        spans AS (
            SELECT {series}, period_start, period_end, any_value(days) AS days,
                   any_value(line_item) AS line_item, min(known_at) AS first_known,
                   max(known_at) AS last_known, list(known_at) AS every_known,
                   last(value ORDER BY known_at, accession_number) AS value,
                   last(accession_number ORDER BY known_at, accession_number) AS accession_number,
                   last(filing_date ORDER BY known_at, accession_number) AS filing_date,
                   last(known_at_basis ORDER BY known_at, accession_number) AS basis
              FROM flows GROUP BY {series}, period_start, period_end
        )
        SELECT l.ticker, l.line_item, l.concept,
               CAST(s.period_end + INTERVAL 1 DAY AS DATE) AS period_start, l.period_end,
               l.value - s.value AS value,
               CASE WHEN (l.last_known, l.basis = 'filing_date')
                         >= (s.last_known, s.basis = 'filing_date')
                    THEN l.accession_number ELSE s.accession_number END AS accession_number,
               greatest(l.filing_date, s.filing_date) AS filing_date
          FROM spans l JOIN spans s USING ({series}, period_start)
         WHERE l.days <= {_YEAR_DAYS} AND s.days >= {low}
           AND date_diff('day', s.period_end, l.period_end) BETWEEN {low} AND {high}
           AND len(list_filter(l.every_known,
                               lambda k: k > greatest(l.first_known, s.first_known)))
               = len(list_filter(s.every_known,
                                 lambda k: k > greatest(l.first_known, s.first_known)))
           AND NOT EXISTS (SELECT 1 FROM spans p
                            WHERE p.ticker = l.ticker AND p.issuer_cik = l.issuer_cik
                              AND p.concept = l.concept AND p.unit = l.unit
                              AND p.period_end = l.period_end
                              AND p.days BETWEEN {low} AND {high})"""
