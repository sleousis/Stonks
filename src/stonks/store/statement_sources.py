"""One statement from two sources, each value from one (REQ-LEAD-HIST-12,
P12, P44).

A US company's figures as filed with the SEC (``filed_fact_versions``,
REQ-LEAD-HIST-8) are the record: they are what was known on the filing
day. The data vendor's statements may hold later corrections and have no
filing to point to. So for each statement period and line item, the SEC
figure known at the decision is used, and the vendor's value only fills a
line item, or a period, the SEC data lacks. A value is never a blend: each
cell comes whole from one source.

:func:`overlay_sec_figures` does the merge on the rows one decision may
read, and returns where each value came from: ``sec`` with the filing's
accession number and the grade ``as_filed``, or ``vendor`` with the
version's own evidence grade. A factor value can then name its source,
filing and grade (:meth:`stonks.store.pit.PointInTimeLake.statement_sources`).

Kept to what matches without a guess:

- monetary figures in ``USD``, per share figures in ``USD/shares`` and
  share counts in ``shares``;
- a flow (income and cash flow) of a year (300 to 400 days) for an annual
  row, of a quarter (70 to 110 days) for a quarterly row; a balance at the
  period end for either;
- the payments the SEC reports as positive figures (:data:`OUTFLOWS`)
  read with the sign of a cash flow, an outflow negative, as the lake
  stores them from the vendor.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from stonks.store.filed_facts import as_filed_values

__all__ = ["OUTFLOWS", "SOURCES_COLUMNS", "overlay_sec_figures", "sec_figures"]

#: Line items the SEC reports as positive payments. The lake stores cash
#: flows signed, an outflow negative (the vendor's capital expenditures),
#: so their SEC figures are read negated.
OUTFLOWS = frozenset({"capital_expenditures", "dividends_paid"})
#: The provenance frame: one row per value of the merged statement.
SOURCES_COLUMNS = (
    "period_end",
    "frequency",
    "line_item",
    "source",
    "accession_number",
    "filing_date",
    "grade",
)
_UNITS = frozenset({"USD", "USD/shares", "shares"})
_FLOW_DAYS = {"A": (300, 400), "Q": (70, 110)}


def _concept_rank() -> dict[tuple[str, str], int]:
    from stonks.ingest.sources.sec_facts import LINE_ITEMS

    return {(item, c): i for item, concepts in LINE_ITEMS.items() for i, c in enumerate(concepts)}


def _sec_line_items() -> frozenset[str]:
    from stonks.ingest.sources.sec_facts import LINE_ITEMS

    return frozenset(LINE_ITEMS)


def sec_figures(facts: pd.DataFrame, table: str, columns: Any) -> pd.DataFrame:
    """The SEC figures of one statement ``table`` from ``facts`` (versions
    known at a decision, :meth:`PointInTimeLake.get_filed_facts`): per
    ``(period_end, frequency, line_item)`` the latest known value of the
    most common element, for the line items among ``columns``. Columns
    ``period_end, frequency, line_item, value, accession_number,
    filing_date``."""
    out_cols = ["period_end", "frequency", "line_item", "value", "accession_number", "filing_date"]
    wanted = _sec_line_items() & set(columns)
    if facts.empty or not wanted:
        return pd.DataFrame(columns=out_cols)
    latest = as_filed_values(facts)
    latest = latest.loc[
        latest["line_item"].isin(sorted(wanted)) & latest["unit"].isin(sorted(_UNITS))
    ]
    if latest.empty:
        return pd.DataFrame(columns=out_cols)
    rows: list[dict[str, Any]] = []
    instant = table == "balance_sheet"
    for fact in latest.to_dict("records"):
        start, end = fact["period_start"], fact["period_end"]
        if instant:
            if start is not None and not pd.isna(start):
                continue
            freqs = ["A", "Q"]
        else:
            if start is None or pd.isna(start):
                continue
            days = (pd.Timestamp(end) - pd.Timestamp(start)).days + 1
            freqs = [f for f, (lo, hi) in _FLOW_DAYS.items() if lo <= days <= hi]
        for freq in freqs:
            rows.append(
                {
                    "period_end": pd.Timestamp(end).date(),
                    "frequency": freq,
                    "line_item": fact["line_item"],
                    "concept": fact["concept"],
                    "value": -float(fact["value"])
                    if fact["line_item"] in OUTFLOWS
                    else float(fact["value"]),
                    "accession_number": fact["accession_number"],
                    "filing_date": fact["filing_date"],
                }
            )
    if not rows:
        return pd.DataFrame(columns=out_cols)
    found = pd.DataFrame(rows)
    rank = _concept_rank()
    found["rank"] = [
        rank.get((i, c), 99) for i, c in zip(found["line_item"], found["concept"], strict=True)
    ]
    found = found.sort_values(by=["rank", "filing_date"], kind="stable")
    found = found.drop_duplicates(["period_end", "frequency", "line_item"], keep="first")
    ordered = pd.DataFrame(found[out_cols]).sort_values(by=["period_end", "frequency", "line_item"])
    return ordered.reset_index(drop=True)


def overlay_sec_figures(
    vendor: pd.DataFrame,
    figures: pd.DataFrame,
    *,
    ticker: str,
    vendor_grades: pd.Series | None = None,
    vendor_source: str = "vendor",
    with_sources: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """``vendor`` (one company's statement rows a decision may read) with
    each value the SEC ``figures`` (:func:`sec_figures`) hold put in its
    place, and a period only the SEC has added. Returns the merged rows and
    the provenance of every non-null value (:data:`SOURCES_COLUMNS`).
    ``vendor_grades`` is each vendor row's evidence grade, aligned by
    position. ``with_sources`` off skips the provenance (``None``), which a
    decision that only reads values does not need."""
    merged = vendor.reset_index(drop=True).copy()
    stamped = "period_end" in merged.columns and pd.api.types.is_datetime64_any_dtype(
        merged["period_end"]
    )

    def day(value: Any) -> Any:
        if value is None or (not isinstance(value, str) and pd.isna(value)):
            return None
        return pd.Timestamp(value) if stamped else pd.Timestamp(value).date()

    grades = (
        pd.Series(vendor_grades.to_numpy(), index=merged.index)
        if vendor_grades is not None
        else pd.Series([None] * len(merged), index=merged.index, dtype=object)
    )
    value_cols = [
        c
        for c in merged.columns
        if c not in {"ticker", "period_end", "frequency", "filing_date", "currency", "source"}
    ]
    sec_cells: dict[tuple[Any, str, str], tuple[str, Any]] = {}
    if not figures.empty:
        periods = list(merged["period_end"]) if "period_end" in merged.columns else []
        freqs = list(merged["frequency"]) if "frequency" in merged.columns else []
        index = {
            (pd.Timestamp(p).date(), str(f)): i
            for i, (p, f) in enumerate(zip(periods, freqs, strict=True))
        }
        for fig in figures.to_dict("records"):
            item = str(fig["line_item"])
            if item not in merged.columns:
                continue
            key = (fig["period_end"], str(fig["frequency"]))
            row = index.get(key)
            if row is None:
                new = dict.fromkeys(merged.columns)
                new.update(
                    {
                        "ticker": ticker,
                        "period_end": day(fig["period_end"]),
                        "frequency": fig["frequency"],
                        "filing_date": day(fig["filing_date"]),
                    }
                )
                merged = pd.concat([merged, pd.DataFrame([new])], ignore_index=True)
                grades = pd.concat([grades, pd.Series([None])], ignore_index=True)
                row = len(merged) - 1
                index[key] = row
            merged.at[row, item] = fig["value"]
            sec_cells[(key[0], key[1], item)] = (fig["accession_number"], fig["filing_date"])
    if "period_end" in merged.columns and len(merged):
        order = merged.sort_values(
            ["period_end", "frequency"], ascending=[False, True], kind="stable"
        ).index
        merged = merged.loc[order].reset_index(drop=True)
        grades = grades.loc[order].reset_index(drop=True)
    if not with_sources:
        return merged, None
    sources: list[dict[str, Any]] = []
    for i in range(len(merged)):
        period = pd.Timestamp(merged.at[i, "period_end"]).date()
        freq = str(merged.at[i, "frequency"])
        for col in value_cols:
            value = merged.at[i, col]
            if value is None or (isinstance(value, float) and pd.isna(value)):
                continue
            sec = sec_cells.get((period, freq, col))
            if sec is not None:
                cell = (period, freq, col, "sec", sec[0], sec[1], "as_filed")
            else:
                filed = merged.at[i, "filing_date"] if "filing_date" in merged.columns else None
                cell = (period, freq, col, vendor_source, None, filed, grades.iloc[i])
            sources.append(dict(zip(SOURCES_COLUMNS, cell, strict=True)))
    return merged, pd.DataFrame(sources, columns=list(SOURCES_COLUMNS))
