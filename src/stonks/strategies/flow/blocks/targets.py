"""What the strategy would like to hold. Every strategy has exactly one."""

from __future__ import annotations

from typing import ClassVar

from stonks.strategies.flow.base import Block, Input, Lane, Node, RulesDraft
from stonks.strategies.flow.questions import RESULT
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words


class Targets(Block):
    kind = "targets"
    lane: ClassVar[Lane] = "holdings"
    question = RESULT
    name = Words("Holdings", "Θέσεις")
    trade_name = Words("Target positions", "Επιθυμητές θέσεις")
    sentence = Words(
        "What the strategy would like to hold. Your portfolio's limits still decide.",
        "Τι θα ήθελε να κρατά η στρατηγική. Τα όρια του χαρτοφυλακίου σας έχουν τον τελευταίο "
        "λόγο.",
    )
    subject = Words("This result", "Αυτό το αποτέλεσμα")
    outputs: ClassVar[tuple[FlowType, ...]] = ()
    inputs: ClassVar[tuple[Input, ...]] = (
        Input(
            "weights",
            "targets",
            Words("How much of each", "Πόσα από τον καθένα"),
            Words("The result", "Το αποτέλεσμα"),
        ),
    )

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        return True
