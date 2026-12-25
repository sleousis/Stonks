"""Where the statement values behind a factor value came from (REQ-LEAD-HIST-12).

A factor on statements reads, at a decision, each period's values as the
point-in-time view gives them: the SEC's figure as filed where the SEC data
has one, the vendor's value elsewhere, each value whole from one source
(:mod:`stonks.store.statement_sources`). :func:`value_sources` lists those
values for one name and day with their source, the filing (accession
number) of an SEC figure, the filing date and the evidence grade
(:mod:`stonks.store.evidence`), for the newest periods the factor can read
then.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

import pandas as pd

from stonks.store.pit import PointInTimeLake

__all__ = ["SOURCE_COLUMNS", "STATEMENT_TABLES", "statement_tables", "value_sources"]

#: The statement tables a factor may read, in the order they are listed.
STATEMENT_TABLES: tuple[str, ...] = ("income_statement", "balance_sheet", "cash_flow_statement")

#: One row per value: the statement, then the provenance columns.
SOURCE_COLUMNS: tuple[str, ...] = (
    "statement",
    "period_end",
    "frequency",
    "line_item",
    "source",
    "accession_number",
    "filing_date",
    "grade",
)


def statement_tables(factor: Any) -> list[str]:
    """The statement tables ``factor`` declares it reads, in a fixed order."""
    declared = set(getattr(factor, "tables", ()) or ())
    return [t for t in STATEMENT_TABLES if t in declared]


def value_sources(
    lake: Any, factor: Any, ticker: str, as_of: date, *, periods: int = 2
) -> pd.DataFrame:
    """The statement values ``factor`` can read for ``ticker`` at a decision
    on the close of ``as_of``: the newest ``periods`` periods of each
    frequency in each of its statement tables, every value with its source
    (``sec`` or ``vendor``), accession number (SEC only), filing date and
    evidence grade (:data:`SOURCE_COLUMNS`). Empty for a factor that reads
    no statements or a name with none known then."""
    tables = statement_tables(factor)
    if not tables:
        return pd.DataFrame(columns=list(SOURCE_COLUMNS))
    pit = PointInTimeLake(lake, datetime.combine(as_of, time()))
    frames: list[pd.DataFrame] = []
    for table in tables:
        found = pit.statement_sources(table, ticker)
        if found.empty:
            continue
        found = found.assign(statement=table)
        found["period_end"] = [pd.Timestamp(p).date() for p in found["period_end"]]
        newest = (
            found[["period_end", "frequency"]]
            .drop_duplicates()
            .sort_values("period_end", ascending=False)
            .groupby("frequency", sort=False)
            .head(periods)
        )
        keep = set(zip(newest["period_end"], newest["frequency"], strict=True))
        mask = [k in keep for k in zip(found["period_end"], found["frequency"], strict=True)]
        frames.append(found[mask])
    if not frames:
        return pd.DataFrame(columns=list(SOURCE_COLUMNS))
    out = pd.concat(frames, ignore_index=True)[list(SOURCE_COLUMNS)]
    out["filing_date"] = [
        None if v is None or (not isinstance(v, str) and pd.isna(v)) else pd.Timestamp(v).date()
        for v in out["filing_date"]
    ]
    order = {t: i for i, t in enumerate(STATEMENT_TABLES)}
    out = out.assign(_t=[order[str(t)] for t in out["statement"]])
    out = out.sort_values(
        ["_t", "period_end", "frequency", "line_item"],
        ascending=[True, False, True, True],
        kind="stable",
    )
    return out.drop(columns="_t").reset_index(drop=True)
