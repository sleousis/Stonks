"""How many numbers of a rule spec can be tuned (REQ-FLOW-HONEST-5).

Every number a person can change to make the past look better counts once:
the days of each measure in use, each limit a condition compares with, how
many names it holds, and each stop that is set. A measure nothing reads
counts for nothing, and one measure read in two places counts once, because
changing it changes both (:func:`~stonks.strategies.rules.meaning.meaning_form`
already works that out).
"""

from __future__ import annotations

import json
from typing import Any

from stonks.strategies.rules.meaning import meaning_form

__all__ = ["tunable_numbers"]

#: The numbers of an indicator.
_SETTINGS = ("period", "fast", "slow")


def tunable_numbers(spec: Any) -> int:
    """The tunable numbers of ``spec`` (raises ``RuleSpecError`` for a spec
    that is not valid)."""
    form = meaning_form(spec)
    measures: dict[str, dict[str, Any]] = {}
    limits = 0
    stack = [form["entry"], form["exit"], form["rank"][0]]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            measures[json.dumps(node, sort_keys=True)] = node
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, float):
            limits += 1
    days = sum(1 for m in measures.values() for key in _SETTINGS if key in m)
    _, top_k, allocation = form["sizing"]
    holding = 1 + (top_k is not None) + (allocation != 1.0)
    stops = sum(1 for s in form["stops"] if s is not None)
    own = sum(1 for v in form.get("own_sizing", {}).values() if isinstance(v, float))
    return days + limits + holding + stops + own
