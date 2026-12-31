"""What the lockbox answered (REQ-LEAD-LIB-2, P7, REQ-LAB-DATA-12).

A lab run that an admin let into the lockbox ends with months nobody tuned
on. :func:`lockbox_answer` splits its test's value curve where the lockbox
starts and reads the kept back months against the practice months before
them, with the one rule every comparison uses
(:func:`stonks.insights.track.track_verdict`, REQ-LEAD-GAP-3):

- **too_little**: fewer than ``min_sessions`` sessions on either side, or
  nothing was held in the kept back months;
- **worse**: the return is under the low end the practice months give over
  the same span (one in twenty), or the fall is deeper than
  ``drop_multiple`` times their deepest one;
- **same**: otherwise, about the same as the practice months.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

import numpy as np

from stonks.insights.track import SESSIONS_PER_YEAR, track_verdict

__all__ = ["AnswerKind", "LockboxAnswer", "lockbox_answer"]

AnswerKind = Literal["worse", "same", "too_little"]

#: One in twenty: the low end of what the practice months give.
_LOW_END = 1.6448536269514722


@dataclass(frozen=True)
class LockboxAnswer:
    answer: AnswerKind
    #: Sessions inside the lockbox.
    sessions: int
    #: Why, in one sentence.
    reason: str


def lockbox_answer(
    days: Sequence[date],
    values: Sequence[float],
    lockbox_start: date,
    *,
    min_sessions: int,
    drop_multiple: float,
) -> LockboxAnswer:
    """The answer of a test's value curve that reaches into the lockbox."""
    closes: dict[date, float] = {}
    for stamp, value in zip(days, values, strict=True):
        # the last value of a day counts (intraday bars)
        closes[stamp.date() if isinstance(stamp, datetime) else stamp] = float(value)
    ordered = sorted(closes)
    split = sum(1 for d in ordered if d < lockbox_start)
    curve = np.asarray([closes[d] for d in ordered], dtype=float)
    inside = len(ordered) - split
    if not np.all(np.isfinite(curve)) or np.any(curve <= 0):
        return LockboxAnswer("too_little", inside, "the test lost everything or has no values")
    if split < min_sessions + 1:
        return LockboxAnswer(
            "too_little", inside, "too few practice sessions before the lockbox to compare with"
        )
    practice, kept = curve[:split], curve[split - 1 :]
    if inside and np.all(kept == kept[0]):
        return LockboxAnswer("too_little", inside, "it held nothing in the kept back months")
    steps = np.diff(np.log(practice))
    low = math.exp(
        float(steps.mean()) * inside - _LOW_END * float(steps.std(ddof=1)) * math.sqrt(inside)
    )
    verdict = track_verdict(
        sessions=inside,
        min_sessions=min_sessions,
        result=float(kept[-1] / kept[0]) - 1.0,
        # carried to a year, as track_verdict expects it
        expected_low=low ** (SESSIONS_PER_YEAR / inside) - 1.0 if inside else None,
        worst_drop=_deepest(kept),
        expected_worst_drop=(_deepest(practice) * drop_multiple) or None,
    )
    kinds: dict[str, AnswerKind] = {
        "on_track": "same",
        "below_test": "worse",
        "too_early": "too_little",
    }
    return LockboxAnswer(kinds[verdict.phrase], inside, verdict.reason)


def _deepest(curve: np.ndarray) -> float:
    """The deepest fall from a peak, as a positive fraction."""
    return float(np.max(1.0 - curve / np.maximum.accumulate(curve)))
