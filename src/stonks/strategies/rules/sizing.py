"""The weights of the rules' own sizes (REQ-FLOW-BLOCK-8).

Pure arithmetic, so the strategy and the preview of the Studio share it.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from stonks.strategies.rules.spec import RuleSpec, ScoreSizing, VolatilitySizing

#: A smaller part of the portfolio than this is not worth an order.
LEAST_WEIGHT = 1e-6


def own_weights(
    rules: RuleSpec, chosen: Sequence[tuple[str, float]], kept: float, cash: float = math.inf
) -> dict[str, float]:
    """The weight of each new buy. ``chosen`` holds the names to buy, the best
    first, with what the size of each rests on: its yearly volatility, the
    distance to its stop or its score. ``kept`` is the part already invested
    and ``cash`` the part in cash. No weight passes the cap, and all of them
    with ``kept`` never pass the money the rules may use."""
    own, sizing = rules.sizing.own, rules.sizing
    assert own is not None
    room = max(0.0, min(sizing.allocation - kept, cash))
    if isinstance(own, ScoreSizing):
        how = next(s.how for s in rules.scores if s.id == own.by)
        money = min(sizing.allocation * len(chosen) / sizing.max_positions, room)
        wanted = split_by_score(chosen, money, how)
    elif isinstance(own, VolatilitySizing):
        wanted = {t: own.swing / measure for t, measure in chosen}
    else:
        wanted = {t: own.risk / measure for t, measure in chosen}
    out: dict[str, float] = {}
    for ticker, weight in wanted.items():
        weight = min(weight, own.cap, room)
        if weight > LEAST_WEIGHT:
            out[ticker] = weight
            room = max(0.0, room - weight)
    return out


def split_by_score(chosen: Sequence[tuple[str, float]], money: float, how: str) -> dict[str, float]:
    """``money`` split by the scores. A place among the others runs from 0 to
    1 and is used as it is. A distance is brought there first, so a name
    below the average still gets a part."""
    if how != "place":
        chosen = [(t, 0.5 + math.atan(score) / math.pi) for t, score in chosen]
    total = sum(score for _, score in chosen)
    if total <= 0:
        return {t: money / len(chosen) for t, _ in chosen}
    return {t: money * score / total for t, score in chosen}
