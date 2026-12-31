"""How long the first words take, against the goal (CHAT-PERF-14).

The goal holds with the model already in memory: a turn that had to load it
first says nothing about speed, so it is left out. A turn whose server does not
report a load is taken as warm."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

#: The goal: half the answers start within 3 s, 19 in 20 within 8 s.
GOAL_P50_MS = 3000
GOAL_P95_MS = 8000
#: A model in memory still reports a few ms of "load". A real one takes seconds.
WARM_LOAD_MS = 1000
#: Fewer warm answers than this say nothing about the slowest one in twenty.
MIN_ANSWERS = 20


@dataclass(frozen=True, slots=True)
class FirstWords:
    answers: int
    p50_ms: float | None
    p95_ms: float | None
    #: None while there are too few answers to say.
    on_goal: bool | None


def _nearest_rank(ordered: list[float], q: float) -> float:
    """The smallest measured value that at least ``q`` of the answers meet."""
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def first_words(turns: Iterable[tuple[float | None, float | None]]) -> FirstWords:
    """From ``(first token ms, load ms)`` of each turn."""
    warm = sorted(
        float(ttft)
        for ttft, load in turns
        if ttft is not None and (load is None or load < WARM_LOAD_MS)
    )
    if not warm:
        return FirstWords(0, None, None, None)
    p50, p95 = _nearest_rank(warm, 0.5), _nearest_rank(warm, 0.95)
    enough = len(warm) >= MIN_ANSWERS
    return FirstWords(
        len(warm), p50, p95, (p50 <= GOAL_P50_MS and p95 <= GOAL_P95_MS) if enough else None
    )
