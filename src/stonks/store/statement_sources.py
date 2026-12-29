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
  share counts in ``shares``. A company whose vendor statements are in
  another currency keeps the vendor's values: its dollar figures at the SEC
  are a convenience translation;
- a flow (income and cash flow) of a year (300 to 400 days) for an annual
  row, of a quarter (70 to 110 days) for a quarterly row; a balance at the
  period end for either. A quarter the company did not print is worked out
  from its longer spans (:mod:`stonks.store.filed_quarters`), and names the
  filing that completed it. An annual row needs an annual report for that
  period end: a balance at the end of June, or the twelve months to June in
  a quarterly report, is no fiscal year;
- a period end within :data:`PERIOD_REACH_DAYS` days of the vendor's is the
  same period: a vendor may stamp 30 September where the company's year
  ended on 24 September. The row keeps the vendor's stamp;
- the payments the SEC reports as positive figures (:data:`OUTFLOWS`)
  read with the sign of a cash flow, an outflow negative, as the lake
  stores them from the vendor;
- a share count (:data:`FIRST_FILED`) reads as it was first filed, not as a
  later report gives it. A report after a split restates the count of the
  year before in new shares, and the readers of a count scale it by the
  splits after its period end themselves, so the split would count twice.

:func:`sec_figures` picks the figures from rows in memory (one decision),
:func:`sec_figures_sql` is the same rule as a query for many names at once
(screens, the evidence report).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd

from stonks.store.filed_facts import FIGURE_KEY, as_filed_values
from stonks.store.filed_quarters import worked_out_sql

__all__ = [
    "FIRST_FILED",
    "OUTFLOWS",
    "PERIOD_REACH_DAYS",
    "SOURCES_COLUMNS",
    "foreign_currency",
    "in_other_currency",
    "overlay_sec_figures",
    "sec_figures",
    "sec_figures_sql",
    "sec_line_items",
    "us_listed",
]

#: Line items the SEC reports as positive payments. The lake stores cash
#: flows signed, an outflow negative (the vendor's capital expenditures),
#: so their SEC figures are read negated.
OUTFLOWS = frozenset({"capital_expenditures", "dividends_paid"})
#: Line items read as first filed (module doc): their count is in the shares
#: of its own period end, which a report after a split no longer gives.
FIRST_FILED = frozenset({"common_stock_shares_outstanding"})
#: Two period ends at most this many days apart are one period.
PERIOD_REACH_DAYS = 10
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
#: Statement columns that hold no figure.
_NOT_FIGURES = frozenset(
    {
        "ticker",
        "period_end",
        "frequency",
        "filing_date",
        "available_date",
        "statement",
        "currency",
        "source",
    }
)
_UNITS = ("USD", "USD/shares", "shares")
#: What the form of an annual report starts with, amendments included.
_ANNUAL_FORMS = ("10-K", "20-F", "40-F")
_FLOW_DAYS = {"A": (300, 400), "Q": (70, 110)}
_FIGURE_COLUMNS = (
    "ticker",
    "period_end",
    "frequency",
    "line_item",
    "value",
    "accession_number",
    "filing_date",
)
#: One value of the merged statement.
_CELL = ["ticker", "period_end", "frequency", "line_item"]
_INSTANT_TABLE = "balance_sheet"


def us_listed(ticker: str) -> bool:
    """Whether ``ticker`` is a US listing (``AAPL.US`` or no suffix), the
    names the SEC data is read for."""
    base, dot, suffix = ticker.rpartition(".")
    return not (dot and base) or suffix.upper() == "US"


def sec_line_items(columns: Iterable[str]) -> list[str]:
    """The line items among ``columns`` the SEC data can hold, sorted."""
    from stonks.ingest.sources.sec_facts import LINE_ITEMS

    return sorted(set(LINE_ITEMS) & set(columns))


def _concept_rank() -> dict[str, int]:
    """How common an element is for its line item (0 is the most common)."""
    from stonks.ingest.sources.sec_facts import LINE_ITEMS

    return {c: i for concepts in LINE_ITEMS.values() for i, c in enumerate(concepts)}


def _days(column: Any) -> pd.Series:
    """A date column as midnight stamps, in one resolution so frames from
    DuckDB and from Python dates can be joined."""
    return pd.Series(pd.to_datetime(column)).dt.normalize().astype("datetime64[us]")


def _no_figures() -> pd.DataFrame:
    return pd.DataFrame(columns=list(_FIGURE_COLUMNS))


def sec_figures(facts: pd.DataFrame, table: str, columns: Iterable[str]) -> pd.DataFrame:
    """The SEC figures of one statement ``table`` from ``facts`` (versions
    known at a decision, :meth:`PointInTimeLake.get_filed_facts`, with the
    quarters :func:`~stonks.store.filed_quarters.with_worked_out_quarters`
    adds when a decision reads them): per
    ``(ticker, period_end, frequency, line_item)`` the latest known value
    (the first for :data:`FIRST_FILED`) of the most common element, for the
    line items among ``columns``.
    Columns ``ticker, period_end, frequency, line_item, value,
    accession_number, filing_date``."""
    wanted = sec_line_items(columns)
    if facts.empty or not wanted:
        return _no_figures()
    usable = facts["line_item"].isin(wanted) & facts["unit"].isin(_UNITS)
    if not bool(usable.any()):
        return _no_figures()
    first = facts["line_item"].isin(sorted(FIRST_FILED))
    chosen = [
        as_filed_values(pd.DataFrame(facts.loc[usable & ~first])),
        as_filed_values(pd.DataFrame(facts.loc[usable & first]), first=True),
    ]
    latest = pd.concat([c for c in chosen if not c.empty], ignore_index=True)
    # a quarter that can no longer be worked out has no value
    latest = pd.DataFrame(latest.loc[latest["value"].notna()]).reset_index(drop=True)
    start, end = _days(latest["period_start"]), _days(latest["period_end"])
    latest = latest.assign(period_start=start, period_end=end)
    reports = facts.loc[facts["form"].str.upper().str.startswith(_ANNUAL_FORMS)]
    years = pd.MultiIndex.from_arrays([reports["ticker"], _days(reports["period_end"])])
    annual = pd.MultiIndex.from_arrays([latest["ticker"], end]).isin(years)
    days = (end - start).dt.days + 1
    parts = []
    for frequency, (lo, hi) in _FLOW_DAYS.items():
        fits = start.isna() if table == _INSTANT_TABLE else days.between(lo, hi)
        if frequency == "A":
            fits &= annual
        parts.append(pd.DataFrame(latest.loc[fits]).assign(frequency=frequency))
    found = pd.concat(parts, ignore_index=True)
    if found.empty:
        return _no_figures()
    paid = found["line_item"].isin(sorted(OUTFLOWS))
    found["value"] = found["value"].astype(float).where(~paid, -found["value"].astype(float))
    ranks = _concept_rank()
    found["rank"] = [ranks.get(str(c), 99) for c in found["concept"]]
    found = found.sort_values(by=["rank", "filing_date", "period_start"], kind="stable")
    found = found.drop_duplicates(_CELL, keep="first")
    return pd.DataFrame(found[list(_FIGURE_COLUMNS)]).sort_values(by=_CELL).reset_index(drop=True)


def sec_figures_sql(
    table: str,
    columns: Iterable[str],
    *,
    known: str = "TRUE",
    as_first_filed: bool = False,
    tickers: str = "$tickers",
) -> str:
    """:func:`sec_figures` as a DuckDB query over ``filed_fact_versions``
    for many names, the list ``tickers`` (a named parameter). ``known`` is a
    condition on the versions a reader may see, ``as_first_filed`` takes
    the first version of every figure instead of the latest, and only the
    figures the filings print."""
    items = ", ".join(f"'{i}'" for i in sec_line_items(columns)) or "''"
    units = ", ".join(f"'{u}'" for u in _UNITS)
    outflows = ", ".join(f"'{o}'" for o in sorted(OUTFLOWS))
    counts = ", ".join(f"'{i}'" for i in sorted(FIRST_FILED))
    first = "TRUE" if as_first_filed else f"line_item IN ({counts})"
    span = (
        "f.period_start IS NULL"
        if table == _INSTANT_TABLE
        else "date_diff('day', f.period_start, f.period_end) + 1 BETWEEN q.lo AND q.hi"
    )
    frequencies = ", ".join(f"('{f}', {lo}, {hi})" for f, (lo, hi) in _FLOW_DAYS.items())
    forms = " OR ".join(f"upper(form) LIKE '{f}%'" for f in _ANNUAL_FORMS)
    seen = f"""(SELECT * FROM filed_fact_versions
                 WHERE ticker = ANY({tickers}) AND line_item IN ({items}) AND unit IN ({units})
                   AND ({known}))"""
    worked_out = ""
    if table != _INSTANT_TABLE and not as_first_filed:
        worked_out = f"UNION ALL BY NAME ({worked_out_sql(seen)})"
    ranks = " ".join(f"WHEN '{c}' THEN {i}" for c, i in sorted(_concept_rank().items()) if i)
    return f"""
        SELECT f.ticker, f.period_end, q.frequency, f.line_item,
               CASE WHEN f.line_item IN ({outflows}) THEN -f.value ELSE f.value END AS value,
               f.accession_number, f.filing_date
          FROM ((SELECT ticker, line_item, concept, period_start, period_end, value,
                        accession_number, filing_date
                   FROM {seen}
                QUALIFY row_number() OVER (PARTITION BY {", ".join(FIGURE_KEY)}
                        ORDER BY CASE WHEN {first} THEN known_at END,
                                 CASE WHEN {first} THEN accession_number END,
                                 known_at DESC, accession_number DESC) = 1)
                {worked_out}) f
          JOIN (VALUES {frequencies}) q(frequency, lo, hi) ON {span}
          LEFT JOIN (SELECT DISTINCT ticker, period_end FROM filed_fact_versions
                      WHERE ticker = ANY({tickers}) AND ({forms}) AND ({known})) y
            ON y.ticker = f.ticker AND y.period_end = f.period_end
         WHERE q.frequency <> 'A' OR y.ticker IS NOT NULL
       QUALIFY row_number() OVER (
                   PARTITION BY f.ticker, f.period_end, q.frequency, f.line_item
                   ORDER BY CASE f.concept {ranks} ELSE 0 END, f.filing_date, f.period_start) = 1"""


def in_other_currency(stated: pd.Series) -> pd.Series:
    """Which of the ``stated`` currencies is another one than the dollar. A
    row that names none counts as dollars."""
    codes = stated.map(lambda c: c.strip().upper() if isinstance(c, str) else "")
    return ~codes.isin(["", "USD"])


def foreign_currency(rows: pd.DataFrame) -> set[str]:
    """The tickers of statement ``rows`` that report in a currency other
    than the dollar. The SEC's dollar figures are not read for them."""
    if rows.empty or "currency" not in rows.columns:
        return set()
    return {str(t) for t in rows.loc[in_other_currency(pd.Series(rows["currency"])), "ticker"]}


def _row_periods(rows: pd.DataFrame, keys: pd.DataFrame) -> pd.Series:
    """The period end of the row each of ``keys`` (unique ``ticker``,
    ``frequency``, ``period_end`` of SEC figures) belongs to: the nearest of
    ``rows`` within :data:`PERIOD_REACH_DAYS`, else the last of the SEC's
    own period ends that lie that close together."""
    reach = timedelta(days=PERIOD_REACH_DAYS)
    by = ["ticker", "frequency"]
    left = keys.reset_index().sort_values("period_end", kind="stable")
    row_end = pd.Series(pd.NaT, index=left.index, dtype="datetime64[us]")
    if not rows.empty:
        right = pd.DataFrame(rows[[*by, "period_end"]]).rename(columns={"period_end": "row_end"})
        right = right.sort_values("row_end", kind="stable")
        matched = pd.merge_asof(
            left,
            right,
            left_on="period_end",
            right_on="row_end",
            by=by,
            direction="nearest",
            tolerance=reach,
        )
        row_end = pd.Series(matched["row_end"].to_numpy(), index=left.index)
    left["row_end"] = row_end
    alone = pd.DataFrame(left.loc[left["row_end"].isna()]).sort_values([*by, "period_end"])
    if not alone.empty:
        fresh = alone.groupby(by, sort=False)["period_end"].diff().gt(reach) | ~alone.duplicated(by)
        last = alone.groupby(fresh.cumsum())["period_end"].transform("max")
        left.loc[alone.index, "row_end"] = last
    return pd.Series(left.set_index("index")["row_end"]).reindex(keys.index)


def _place(merged: pd.DataFrame, figures: pd.DataFrame) -> pd.DataFrame:
    """``figures`` that belong in the statement ``merged``, their
    ``period_end`` that of the row they go in, one per cell."""
    use = figures["line_item"].isin(list(merged.columns))
    use &= ~figures["ticker"].astype(str).isin(sorted(foreign_currency(merged)))
    found = pd.DataFrame(figures.loc[use]).reset_index(drop=True)
    if found.empty:
        return found
    found = found.assign(
        ticker=found["ticker"].astype(str),
        frequency=found["frequency"].astype(str),
        period_end=_days(found["period_end"]),
    )
    rows = pd.DataFrame(
        {
            "ticker": merged["ticker"].astype(str),
            "frequency": merged["frequency"].astype(str),
            "period_end": _days(merged["period_end"]),
        }
    )
    keys = pd.DataFrame(found[["ticker", "frequency", "period_end"]]).drop_duplicates()
    keys = keys.assign(row_end=_row_periods(rows, keys))
    found = found.merge(keys, on=["ticker", "frequency", "period_end"], how="left")
    found["off"] = (found["period_end"] - found["row_end"]).abs()
    found = found.sort_values("off", kind="stable").assign(period_end=found["row_end"])
    return found.drop_duplicates(_CELL, keep="first").drop(columns=["off", "row_end"])


def _cells(rows: pd.DataFrame) -> pd.MultiIndex:
    return pd.MultiIndex.from_arrays(
        [
            rows["ticker"].astype(str).to_numpy(dtype=object),
            _days(rows["period_end"]).to_numpy(),
            rows["frequency"].astype(str).to_numpy(dtype=object),
        ],
        names=["ticker", "period_end", "frequency"],
    )


def overlay_sec_figures(
    vendor: pd.DataFrame,
    figures: pd.DataFrame,
    *,
    vendor_grades: pd.Series | None = None,
    vendor_source: str = "vendor",
    with_sources: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """``vendor`` (statement rows a decision may read, one row per ticker,
    period and frequency) with each value the SEC ``figures``
    (:func:`sec_figures`) hold put in its place, and a period only the SEC
    has added, newest period first. Returns the merged rows and the
    provenance of every non-null value of one company
    (:data:`SOURCES_COLUMNS`). ``vendor_grades`` is each vendor row's
    evidence grade, aligned by position. ``with_sources`` off skips the
    provenance (``None``), which a decision that only reads values does not
    need."""
    merged = vendor.reset_index(drop=True).copy()
    grades = (
        pd.Series(vendor_grades.to_numpy(), index=merged.index, dtype=object)
        if vendor_grades is not None
        else pd.Series([None] * len(merged), index=merged.index, dtype=object)
    )
    placed = figures if figures.empty else _place(merged, figures)
    if not placed.empty:
        merged = _with_new_periods(merged, placed)
        grades = grades.reindex(merged.index)
        wide = placed.pivot(
            index=["ticker", "period_end", "frequency"], columns="line_item", values="value"
        )
        filled = wide.reindex(_cells(merged))
        for item in wide.columns:
            sec = pd.Series(filled[item]).to_numpy(dtype=float)
            stored = pd.Series(pd.to_numeric(merged[item], errors="coerce"))
            values = stored.to_numpy(dtype=float)
            merged[item] = np.where(np.isnan(sec), values, sec)
    if "period_end" in merged.columns and len(merged):
        merged = merged.sort_values(
            ["period_end", "frequency"], ascending=[False, True], kind="stable"
        )
        grades = grades.loc[merged.index].reset_index(drop=True)
        merged = merged.reset_index(drop=True)
    if not with_sources:
        return merged, None
    return merged, _sources(merged, placed, grades, vendor_source)


def _with_new_periods(merged: pd.DataFrame, placed: pd.DataFrame) -> pd.DataFrame:
    """``merged`` with an empty dollar row for each period of ``placed`` it
    lacks, filed when its first figure was."""
    known = _cells(merged)
    periods = placed.assign(filing_date=_days(placed["filing_date"]))
    first = pd.Series(
        periods.groupby(["ticker", "period_end", "frequency"], sort=True)["filing_date"].min()
    )
    new = pd.DataFrame(pd.Series(first.loc[~first.index.isin(known)]).reset_index())
    if new.empty:
        return merged

    def like(column: str) -> Any:
        """The new stamps in the type ``merged`` keeps that column in."""
        stored = merged[column]
        if pd.api.types.is_datetime64_any_dtype(stored):
            return new[column].astype(stored.dtype)
        return pd.Series([d.date() for d in new[column]], index=new.index, dtype=object)

    rows: dict[str, Any] = {
        "ticker": new["ticker"],
        "period_end": like("period_end"),
        "frequency": new["frequency"],
    }
    if "filing_date" in merged.columns:
        rows["filing_date"] = like("filing_date")
    if "currency" in merged.columns:
        rows["currency"] = "USD"
    extra = pd.DataFrame(rows)
    if merged.empty:
        return extra.reindex(columns=merged.columns)
    return pd.concat([merged, extra], ignore_index=True)


def _sources(
    merged: pd.DataFrame, placed: pd.DataFrame, grades: pd.Series, vendor_source: str
) -> pd.DataFrame:
    """Where each non-null value of ``merged`` came from."""
    filings: dict[tuple[Any, str, str], tuple[Any, Any]] = {}
    if not placed.empty:
        names = ["period_end", "frequency", "line_item", "accession_number", "filing_date"]
        for end, freq, item, accession, filed in zip(*(placed[n] for n in names), strict=True):
            filings[(pd.Timestamp(end).date(), str(freq), str(item))] = (accession, filed)
    figures = [c for c in merged.columns if c not in _NOT_FIGURES]
    sources: list[dict[str, Any]] = []
    for i, row in enumerate(merged.to_dict("records")):
        period, freq = pd.Timestamp(row["period_end"]).date(), str(row["frequency"])
        for col in figures:
            value = row[col]
            if value is None or (isinstance(value, float) and pd.isna(value)):
                continue
            filing = filings.get((period, freq, col))
            if filing is not None:
                cell = (period, freq, col, "sec", filing[0], filing[1], "as_filed")
            else:
                filed = row.get("filing_date")
                cell = (period, freq, col, vendor_source, None, filed, grades.iloc[i])
            sources.append(dict(zip(SOURCES_COLUMNS, cell, strict=True)))
    return pd.DataFrame(sources, columns=list(SOURCES_COLUMNS))
