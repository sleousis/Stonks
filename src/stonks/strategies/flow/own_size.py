"""The shared part of the How much blocks that size each buy on its own
(REQ-FLOW-BLOCK-8).

A block answers with shares of the money for the names Hold picked. It has no
setting that reaches a limit, a risk rule, a halt or a gate: those come after
it and only make an order smaller (REQ-FLOW-TEST-4).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow.base import (
    Block,
    BlockSettings,
    Input,
    Lane,
    Node,
    RulesDraft,
    Setting,
    SettingProblem,
)
from stonks.strategies.flow.document import FlowBlock
from stonks.strategies.flow.questions import HOW_MUCH
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words

PICKS = Input(
    "picks",
    "picks",
    Words("Stocks to hold", "Τίτλοι προς κατοχή"),
    Words("This split", "Αυτή η μοιρασιά"),
)


class OwnSizeSettings(BlockSettings):
    most_in_one: float = Field(default=0.25, gt=0.0, le=1.0)
    share: float = Field(default=1.0, gt=0.0, le=1.0)


OWN_SIZE_SETTINGS: Mapping[str, Setting] = {
    "most_in_one": Setting(
        Words("At most in one stock", "Το πολύ σε έναν τίτλο"),
        Words(
            "No buy is larger than this part of the portfolio.",
            "Καμία αγορά δεν ξεπερνά αυτό το μέρος του χαρτοφυλακίου.",
        ),
        unit="share",
    ),
    "share": Setting(
        Words("Money to use", "Χρήματα προς χρήση"),
        Words("The rest stays in cash.", "Τα υπόλοιπα μένουν σε μετρητά."),
        unit="share",
    ),
}


class OwnSize(Block):
    """Subclass with words, settings and :meth:`own`."""

    lane: ClassVar[Lane] = "how_much"
    question = HOW_MUCH
    subject = Words("This split", "Αυτή η μοιρασιά")
    outputs: ClassVar[tuple[FlowType, ...]] = ("targets",)
    inputs: ClassVar[tuple[Input, ...]] = (PICKS,)

    def own(self, node: Node) -> dict[str, Any]:
        """This block as ``sizing.own`` of the rules, without its cap."""
        raise NotImplementedError

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        s = node.settings
        rules.sizing |= {"allocation": s.share, "own": {**self.own(node), "cap": s.most_in_one}}
        return True

    def problems_behind(
        self, settings: Mapping[str, Any], sources: Mapping[str, FlowBlock]
    ) -> Iterator[SettingProblem]:
        picks = sources.get("picks")
        if picks is not None and picks.kind == "decide.pairs":
            yield SettingProblem(
                "in.picks",
                Words(
                    "A pair is always bought in two equal halves, so this split does not fit it.",
                    "Ένα ζευγάρι αγοράζεται πάντα σε δύο ίσα μισά, οπότε αυτή η μοιρασιά δεν "
                    "του ταιριάζει.",
                ),
                Words("Use Equal parts.", "Βάλτε το «Ίσα μέρη»."),
            )
