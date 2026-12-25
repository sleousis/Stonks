"""How often a test told the truth in this install (REQ-LEAD-LIB-9, P2, P14).

The figure is "7 of 12": of the strategies that finished their paper
period, how many did as well as their test suggested. Every strategy
counts, whatever its status now, so a stopped or retired one never drops
out and the figure has no survivors only.

- The paper period is the strategy's model book over the trial days the
  go-live gate asks of it (:func:`stonks.production.golive.required_paper_days`).
  Only those first days are judged: what came after is not the paper
  period.
- It did as well as its test suggested when its paper return over those
  days is no more than the gate's ``max_drift`` below the return its test
  expected over the same span (the ``oos`` report's yearly return). No
  expectation on record never counts as doing well.
- A strategy retired after at least one paper day but before the end of its
  period left its paper period early and counts as falling short.
- A strategy still in its paper period is not counted yet.

Below :data:`MIN_SHOWN` finished strategies the figure says how many have
finished and holds back how many did well: a share of a handful says
nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from stonks.config import GoLivePolicy
from stonks.core.protocols import SurvivalReport
from stonks.production.golive import PaperPeriod, required_paper_days
from stonks.production.pnl import daily_pnl

#: Fewest finished paper periods before the share is shown.
MIN_SHOWN = 10

PaperOutcome = Literal["running", "held_up", "fell_short"]


class TrackRecord(BaseModel):
    """Strategies that finished their paper period, and how many held up."""

    finished: int = Field(
        description="Strategies of every status that finished their paper period."
    )
    held_up: int | None = Field(
        description="How many of them did as well as their test suggested."
        " Null below min_shown finished."
    )
    shown: bool = Field(description="True from min_shown finished paper periods.")
    min_shown: int = Field(
        default=MIN_SHOWN, description="Finished paper periods needed before a share is shown."
    )


@dataclass(frozen=True)
class PaperEntry:
    status: str
    #: The model book's value by day, oldest first.
    points: Sequence[tuple[date, float]]
    reports: Sequence[SurvivalReport] = field(default_factory=list)


def paper_outcome(entry: PaperEntry, policy: GoLivePolicy) -> PaperOutcome:
    """Where one strategy stands: see the module doc."""
    need = required_paper_days(entry.reports, policy)
    points = list(entry.points)
    if len(points) < need:
        return "fell_short" if entry.status == "retired" and points else "running"
    period = PaperPeriod(
        strategy_id="",
        status=entry.status,
        source="shadow",
        rows=daily_pnl(points[:need]),
        trades=0,
        reports=list(entry.reports),
    )
    drift = period.drift
    return "held_up" if drift is not None and drift >= -policy.max_drift else "fell_short"


def track_record(entries: Sequence[PaperEntry], policy: GoLivePolicy) -> TrackRecord:
    outcomes = [paper_outcome(e, policy) for e in entries]
    finished = sum(1 for o in outcomes if o != "running")
    shown = finished >= MIN_SHOWN
    return TrackRecord(
        finished=finished,
        held_up=sum(1 for o in outcomes if o == "held_up") if shown else None,
        shown=shown,
    )
