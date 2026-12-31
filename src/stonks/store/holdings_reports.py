"""Which 13F holdings reports stand for a manager's quarter (DuckDB 044).

A quarter is a chain of reports. The cover page of an amendment says what it
does: a *restatement* takes the place of everything filed before it for the
quarter, and *new holdings* are added to what stands. Reading only the first,
the newest or the largest report gives a wrong portfolio.

Some reports do not say. An amendment that names no kind, or a second plain
report for the same quarter, may replace or add, so neither is applied and
the quarter is flagged. When an unclear amendment is all there is, it is
given and flagged. ``resolution`` names what was found for the quarter:

- ``original``: one plain report.
- ``restated``, ``extended``, ``restated_and_extended``: amendments applied.
- ``additions_only``: new holdings with no report to add them to, so it is a
  part of the portfolio.
- ``unclear_amendment``, ``unclear_second_report``: a report was left out.
- ``unclear_amendment_only``: nothing but an amendment of no stated kind.

A security in both a report and the new holdings added to it counts twice on
purpose: the manager reported more of it.

The rules are ported from Vibe-Trading,
``agent/src/tools/institutional_holdings_tool.py`` (third_party/vibe-trading).
Copyright (c) 2026 Vibe-Trading Contributors, MIT. Changed: they work on
stored reports instead of fetching them, and new holdings that a later
restatement covers are replaced with the rest.

Pure pandas, shared by the lake and the point-in-time view: resolve the
reports known at a decision and the answer is the one of that moment (P12).
"""

from __future__ import annotations

from typing import Any

import pandas as pd

__all__ = ["RESOLUTION", "resolve", "standing_lines"]

RESOLUTION = "resolution"


def _missing(value: Any) -> bool:
    return value is None or bool(pd.isna(value))


def resolve(reports: pd.DataFrame) -> pd.DataFrame:
    """Per accession number: ``applied`` and the ``resolution`` of its
    quarter. ``reports`` has one row per report."""
    applied: dict[str, bool] = {}
    resolution: dict[str, str] = {}
    chains: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for row in reports.to_dict("records"):
        chains.setdefault((row["filer_cik"], row["report_period"]), []).append(row)
    for chain in chains.values():
        stands, how = _walk(chain)
        for row in chain:
            accession = str(row["accession_number"])
            applied[accession] = accession in stands
            resolution[accession] = how
    return pd.DataFrame(
        {"applied": pd.Series(applied, dtype=bool), RESOLUTION: pd.Series(resolution, dtype=object)}
    )


def _role(row: dict[str, Any]) -> str:
    role = row["report_role"]
    # stored before the cover page was read
    return "original" if _missing(role) else str(role)


def _order(row: dict[str, Any]) -> tuple[Any, ...]:
    """Plain reports first, then amendments as filed. Two filed on one day
    are told apart by their number."""
    number = row["amendment_number"]
    return (
        _role(row) != "original",
        pd.Timestamp(row["filing_date"]),
        0 if _missing(number) else int(number),
        pd.Timestamp(row["known_at"]),
        str(row["accession_number"]),
    )


def _walk(chain: list[dict[str, Any]]) -> tuple[set[str], str]:
    stands: list[str] = []
    restated = extended = based = second = False
    unclear: list[str] = []
    for row in sorted(chain, key=_order):
        accession, role = str(row["accession_number"]), _role(row)
        if role == "restatement":
            stands, restated, extended, based = [accession], True, False, True
        elif role == "new_holdings":
            stands.append(accession)
            extended = True
        elif role == "original" and not based:
            stands, based = [accession], True
        elif role == "original":
            second = True
        else:
            unclear.append(accession)
    if not stands:
        return {unclear[-1]}, "unclear_amendment_only"
    if not based:
        how = "additions_only"
    elif unclear:
        how = "unclear_amendment"
    elif second:
        how = "unclear_second_report"
    elif restated:
        how = "restated_and_extended" if extended else "restated"
    else:
        how = "extended" if extended else "original"
    return set(stands), how


def standing_lines(lines: pd.DataFrame, reports: pd.DataFrame) -> pd.DataFrame:
    """The holdings ``lines`` of the reports that stand among ``reports``,
    with their quarter's ``resolution``. ``reports`` must hold every report
    of those managers, also one without any of these lines: a restatement
    that drops a security has no line for it."""
    if lines.empty or reports.empty:
        return lines.iloc[:0].assign(**{RESOLUTION: pd.Series(dtype=object)})
    found = resolve(reports)
    how = dict(zip(found.index, found[RESOLUTION], strict=True))
    stands = {a for a, applied in zip(found.index, found["applied"], strict=True) if applied}
    keys = [str(a) for a in lines["accession_number"]]
    kept = lines.loc[[a in stands for a in keys]]
    return kept.assign(**{RESOLUTION: [how[a] for a in keys if a in stands]})
