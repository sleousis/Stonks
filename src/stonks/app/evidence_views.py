"""The API views of how point in time a result's data is (REQ-LEAD-HIST-2
to -4, :mod:`stonks.lab.evidence`), shared by tear sheets, rank tests, lab
runs and backtests."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

__all__ = ["EvidenceView", "NonUsNoteView", "YearCoverageView", "YearGradesView", "evidence_view"]


class YearGradesView(BaseModel):
    """The values a result could read in one year, per evidence grade
    (``as_filed``, ``seen_live``, ``loaded_later``, ``date_assumed``)."""

    year: int
    counts: dict[str, int] = Field(default_factory=dict)
    total: int = 0
    #: At least 95% of the year's values are as filed or seen live.
    point_in_time: bool = True


class YearCoverageView(BaseModel):
    """Members with a value in one year, active and since-delisted apart."""

    year: int
    active: int
    active_with_value: int
    delisted: int
    delisted_with_value: int
    #: How many points fewer delisted names have a value.
    gap_points: float | None = None
    #: The gap is over 10 points (REQ-LEAD-HIST-3).
    warn: bool = False


class NonUsNoteView(BaseModel):
    """Statements of non-US names are point in time only from ``first_live``
    (null: never stored live), REQ-LEAD-HIST-4."""

    tickers: list[str] = Field(default_factory=list)
    first_live: str | None = None
    sentence: str = ""


class EvidenceView(BaseModel):
    """How point in time the data behind a result is, per year
    (REQ-LEAD-HIST-2 to -4, :mod:`stonks.lab.evidence`)."""

    #: Which years are not point in time, in one sentence (empty: no data).
    sentence: str = ""
    statements: list[YearGradesView] = Field(default_factory=list)
    sectors: list[YearGradesView] = Field(default_factory=list)
    estimates: list[YearGradesView] = Field(default_factory=list)
    coverage: list[YearCoverageView] = Field(default_factory=list)
    non_us: NonUsNoteView | None = None
    #: The member count per statement table read, so a gap in one input
    #: is not hidden by another (REQ-LEAD-HIST-3).
    by_table: dict[str, list[YearCoverageView]] = Field(default_factory=dict)


def evidence_view(found: dict[str, Any] | None) -> EvidenceView | None:
    """The view of :meth:`stonks.lab.evidence.EvidenceReport.to_dict`
    (``None`` stays ``None``)."""
    return EvidenceView.model_validate(found) if found is not None else None
