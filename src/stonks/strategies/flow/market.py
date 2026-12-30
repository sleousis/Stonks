"""One yes or no for the whole market, and how it holds back new buys
(REQ-FLOW-BLOCK-4, REQ-FLOW-WIRE-3)."""

from __future__ import annotations

from typing import Any, ClassVar

from stonks.strategies.flow.base import Block, Lane, RulesDraft
from stonks.strategies.flow.questions import MARKET, Question
from stonks.strategies.flow.types import FlowType


class MarketGate(Block):
    """Gives one yes or no for the whole market. Hold buys only while it is
    yes, and sells always go through."""

    lane: ClassVar[Lane] = "decide"
    question: ClassVar[Question] = MARKET
    outputs: ClassVar[tuple[FlowType, ...]] = ("market",)


def add_signs(rules: RulesDraft, signs: list[dict[str, Any]]) -> None:
    """Hold back new buys on any one of ``signs`` too (k = 1), so every sign
    of every gate must be calm. The same sign twice counts once."""
    known = list((rules.regime or {}).get("conditions", ()))
    known += [s for s in signs if s not in known]
    rules.regime = {"conditions": known, "k": 1} if known else None
