"""The same money in each name."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import (
    Block,
    BlockSettings,
    Input,
    Lane,
    Node,
    RulesDraft,
    Setting,
)
from stonks.strategies.flow.questions import HOW_MUCH
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words


class SizeEqual(Block):
    kind = "size.equal"
    lane: ClassVar[Lane] = "how_much"
    question = HOW_MUCH
    name = Words("Equal parts", "Ίσα μέρη")
    trade_name = Words("Equal weight", "Ίση στάθμιση")
    sentence = Words(
        "Puts the same part of the money into each place.",
        "Βάζει το ίδιο μέρος των χρημάτων σε κάθε θέση.",
    )
    subject = Words("This split", "Αυτή η μοιρασιά")
    outputs: ClassVar[tuple[FlowType, ...]] = ("targets",)
    inputs: ClassVar[tuple[Input, ...]] = (
        Input(
            "picks",
            "picks",
            Words("Stocks to hold", "Τίτλοι προς κατοχή"),
            Words("This split", "Αυτή η μοιρασιά"),
        ),
    )

    class Settings(BlockSettings):
        share: float = Field(default=1.0, gt=0.0, le=1.0)

    settings: ClassVar[Mapping[str, Setting]] = {
        "share": Setting(
            Words("Money to use", "Χρήματα προς χρήση"),
            Words("The rest stays in cash.", "Τα υπόλοιπα μένουν σε μετρητά."),
            unit="share",
        )
    }

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        rules.sizing["allocation"] = node.settings.share
        return True
