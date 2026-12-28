"""How far a strategy got, in five words (REQ-LEAD-LIB-2, REQ-LEAD-LIB-4).

One ladder, worked out by the server and never typed by anybody:

1. **Idea only**: nothing on record yet.
2. **Tested on past years**: it has a robustness test on record, or its maker
   saw a test of these rules over at least a year.
3. **Passed the robustness tests**: the go-live gate's own checks of the
   whole suite, with trading costs (:func:`stonks.production.golive.robustness_checks`).
4. **Held up in its lockbox**: the months the lab keeps back looked about the
   same as the practice months (:mod:`stonks.insights.lockbox`).
5. **Held up on paper**: its model book covers the days the gate asks for and
   reads On track (:func:`stonks.production.golive.paper_track`).

A strategy stands on the highest rung whose check and all lower checks pass.
When its model book, or the sleeve it trades once approved, reads Below what
its test suggested, it fell short of its test: it loses the last rung at the
next trading run and keeps the first day it read so. Returns, ratios and
what anybody holds are never part of the answer.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal, get_args

from stonks.config import GoLivePolicy
from stonks.core.protocols import needed
from stonks.insights.lockbox import AnswerKind
from stonks.production.golive import (
    PaperPeriod,
    paper_track,
    required_paper_days,
    robustness_checks,
)
from stonks.production.pnl import PnlRow

__all__ = ["LEVELS", "LEVEL_WORDS", "EvidenceKey", "EvidenceLevel", "evidence_level"]

EvidenceKey = Literal["idea", "tested", "robust", "lockbox", "paper"]
#: Lowest first.
LEVELS: tuple[EvidenceKey, ...] = get_args(EvidenceKey)
LEVEL_WORDS: dict[EvidenceKey, str] = {
    "idea": "Idea only",
    "tested": "Tested on past years",
    "robust": "Passed the robustness tests",
    "lockbox": "Held up in its lockbox",
    "paper": "Held up on paper",
}


@dataclass(frozen=True)
class EvidenceLevel:
    level: EvidenceKey
    #: Sessions its model book held up, 0 once it fell short.
    days_on_paper: int = 0
    #: The first day of the stretch that reads below its test, up to today.
    fell_short_on: date | None = None
    #: The ids of the robustness tests it failed.
    failed_tests: tuple[str, ...] = ()

    @property
    def rank(self) -> int:
        """0 for Idea only, 4 for Held up on paper."""
        return LEVELS.index(self.level)

    @property
    def words(self) -> str:
        return LEVEL_WORDS[self.level]


def evidence_level(
    period: PaperPeriod,
    model_book: Sequence[PnlRow],
    policy: GoLivePolicy,
    *,
    tested: bool = False,
    lockbox: AnswerKind | None = None,
) -> EvidenceLevel:
    """``period`` is the gate's own view of the strategy (its sleeve once
    approved), ``model_book`` the rows of its model book. ``tested`` says a
    test of these rules over at least a year was seen. ``lockbox`` is the
    answer on record for these rules."""
    reports = needed(period.reports)
    days = required_paper_days(period.reports, policy)
    book = replace(period, rows=list(model_book))
    short = [
        day
        for p in ([book, period] if period.source == "sleeve" else [book])
        if (day := _below_since(p, days)) is not None
    ]
    checks = (
        tested or bool(reports),
        all(c.passed for c in robustness_checks(period, policy)),
        lockbox == "same",
        not short and paper_track(book, min_sessions=days).phrase == "on_track",
    )
    rung = next((i for i, passed in enumerate(checks) if not passed), len(checks))
    return EvidenceLevel(
        level=LEVELS[rung],
        days_on_paper=0 if short else book.days,
        fell_short_on=min(short) if short else None,
        failed_tests=tuple(dict.fromkeys(r.test_id for r in reports if not r.passed)),
    )


def _below_since(period: PaperPeriod, min_sessions: int) -> date | None:
    """The first day of the stretch, up to the last row, that reads below
    what the test suggested."""
    first = None
    for n in range(len(period.rows), 0, -1):
        part = replace(period, rows=period.rows[:n])
        if paper_track(part, min_sessions=min_sessions).phrase != "below_test":
            break
        first = part.rows[-1].day
    return first
