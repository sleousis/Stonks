"""Yearly figures of EU and UK companies as filed
(``european_fact_versions``, REQ-LEAD-HIST-14, P12).

One row per version of a figure, by the company's LEI. A decision reads
them through :class:`~stonks.store.pit.PointInTimeLake`, which shows a
version only from the day after the index added its report. Reading by
ticker joins the LEI on the instrument, so two listings of one company
read the same figures.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

import pandas as pd
from pydantic import BaseModel, ConfigDict

__all__ = [
    "EuropeanFactRow",
    "latest_european_facts",
    "leis_of",
    "read_european_facts",
    "store_european_facts",
]


class EuropeanFactRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    issuer_lei: str
    line_item: str
    #: The IFRS element, for example ``ifrs-full:Assets``.
    concept: str
    #: The unit as filed: ``EUR``, ``GBP/shares``, ``shares``.
    unit: str
    #: ``None`` for a figure at one instant.
    period_start: date | None = None
    period_end: date
    #: Length of the period, 0 for a figure at one instant.
    days: int
    #: The day the reported year ended.
    report_end: date
    country: str
    filing_sha256: str
    #: When the index added the report.
    added_at: datetime
    known_at: datetime
    value: float
    source: str


_COLS = tuple(EuropeanFactRow.model_fields)


def leis_of(lake: Any, tickers: Sequence[str] | None = None) -> dict[str, list[str]]:
    """``{LEI: its tickers}`` of the instruments that have one, all of them
    or ``tickers`` only."""
    where = "" if tickers is None else " AND id = ANY(?)"
    rows = lake.con.execute(
        f"SELECT upper(trim(lei)), id FROM instruments WHERE length(trim(lei)) = 20{where}"
        " ORDER BY id",
        [] if tickers is None else [list(tickers)],
    ).fetchall()
    out: dict[str, list[str]] = {}
    for lei, ticker in rows:
        out.setdefault(str(lei), []).append(str(ticker))
    return out


def store_european_facts(lake: Any, rows: Sequence[EuropeanFactRow]) -> int:
    """Add the versions not stored yet. A stored version never changes and
    is never deleted, so when a figure was first known stays the record."""
    if not rows:
        return 0
    frame = pd.DataFrame([r.model_dump() for r in rows], columns=list(_COLS))
    cols = ", ".join(_COLS)
    with lake.transaction(), lake._registered(frame, "_eu_facts"):
        before = lake.con.execute("SELECT COUNT(*) FROM european_fact_versions").fetchone()[0]
        lake.con.execute(
            f"INSERT INTO european_fact_versions ({cols}) SELECT {cols} FROM _eu_facts"
            " ON CONFLICT DO NOTHING"
        )
        after = lake.con.execute("SELECT COUNT(*) FROM european_fact_versions").fetchone()[0]
    return int(after) - int(before)


def read_european_facts(lake: Any, tickers: Sequence[str] | None = None) -> pd.DataFrame:
    """Every stored version with its ticker, oldest known first."""
    where = "" if tickers is None else " WHERE i.id = ANY(?)"
    cols = ", ".join(f"f.{c}" for c in _COLS)
    frame = lake.con.execute(
        f"SELECT i.id AS ticker, {cols} FROM european_fact_versions f"
        f" JOIN instruments i ON upper(trim(i.lei)) = f.issuer_lei{where}"
        " ORDER BY f.known_at, f.filing_sha256, f.concept, f.period_end, i.id",
        [] if tickers is None else [list(tickers)],
    ).fetchdf()
    for col in ("period_start", "period_end", "report_end"):
        frame[col] = [None if pd.isna(v) else pd.Timestamp(v).date() for v in frame[col]]
    return frame


def latest_european_facts(versions: pd.DataFrame) -> pd.DataFrame:
    """Per figure the newest version in ``versions``."""
    if versions.empty:
        return versions
    key = ["ticker", "concept", "unit", "days", "period_end"]
    return versions.drop_duplicates(subset=key, keep="last").reset_index(drop=True)
