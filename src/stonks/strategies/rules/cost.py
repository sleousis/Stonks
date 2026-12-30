"""What a test of a rule strategy costs, before it starts (REQ-FLOW-LIMIT-2).

The estimate grows with the names, the bars of the window, the blocks
(indicators and condition parts) and the longest indicator window. The
rates come from ``uv run python -m tools.benchmark rules`` on the reference
PC and live in ``[studio.tests]``. A test over the limit is never shortened:
the person is offered fewer names, or a lab job.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from stonks.core.interval import Interval
from stonks.strategies.rules.interpreter import window_size
from stonks.strategies.rules.spec import (
    AllCondition,
    AnyCondition,
    NotCondition,
    RuleSpec,
)

#: Trading bars of a market day per hour of a calendar day, roughly: about
#: 6.5 open hours on 252 of 365 days.
_DAYS_TRADED = 252 / 365
_HOURS_OPEN = 6.5


@dataclass(frozen=True)
class Rates:
    per_name_bar: float
    per_block: float
    per_window_bar: float


@dataclass(frozen=True)
class Estimate:
    seconds: float
    names: int
    bars: int
    blocks: int
    window: int
    #: Most names that fit the limit with the same window, at least 1.
    names_that_fit: int


def blocks_of(spec: RuleSpec) -> int:
    """Indicators plus the parts of the buy and sell rules."""
    parts = 0
    stack: list[object] = [spec.entry, spec.exit]
    if spec.breadth is not None:
        stack.append(spec.breadth.condition)
    while stack:
        node = stack.pop()
        if node is None:
            continue
        parts += 1
        if isinstance(node, AllCondition | AnyCondition):
            stack.extend(node.conditions)
        elif isinstance(node, NotCondition):
            stack.append(node.condition)
    return len(spec.indicators) + parts


def bars_between(start: date, end: date, interval: Interval) -> int:
    """About how many bars the window holds."""
    days = max(1, (end - start).days + 1)
    length = max(1.0, interval.to_timedelta().total_seconds())
    open_seconds = _HOURS_OPEN * 3600 if interval.is_intraday else 86_400
    return max(1, math.ceil(days * _DAYS_TRADED * open_seconds / length))


def estimate(spec: RuleSpec, *, names: int, bars: int, rates: Rates, limit: float) -> Estimate:
    blocks = blocks_of(spec)
    window = window_size(spec)
    per_name = bars * (
        rates.per_name_bar + rates.per_block * blocks + rates.per_window_bar * window
    )
    seconds = max(1, names) * per_name
    fits = max(1, int(limit // per_name)) if per_name > 0 and limit > 0 else max(1, names)
    return Estimate(seconds, names, bars, blocks, window, min(max(1, names), fits))
