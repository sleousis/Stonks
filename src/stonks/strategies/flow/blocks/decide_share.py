"""One yes or no for the market from the yes and no of every name: the block
between a condition and the whole market (REQ-FLOW-WIRE-3)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import BlockSettings, Input, Node, RulesDraft, Setting
from stonks.strategies.flow.market import MarketGate
from stonks.strategies.flow.words import Words


class DecideShare(MarketGate):
    kind = "decide.share"
    place = 20
    name = Words("Enough stocks say yes", "Αρκετοί τίτλοι λένε ναι")
    trade_name = Words("Market breadth", "Εύρος αγοράς")
    sentence = Words(
        "Asks every stock the same question and says yes when enough of them say yes. It only "
        "holds back new buys.",
        "Κάνει σε κάθε τίτλο την ίδια ερώτηση και λέει ναι όταν αρκετοί λένε ναι. Συγκρατεί μόνο "
        "τις νέες αγορές.",
    )
    subject = Words("The share of stocks", "Το ποσοστό των τίτλων")
    inputs: ClassVar[tuple[Input, ...]] = (
        Input(
            "says",
            "yes_no",
            Words("Ask every stock", "Ρώτα κάθε τίτλο"),
            Words("The share of stocks", "Το ποσοστό των τίτλων"),
        ),
    )
    #: Who is asked on each day.
    reads = ("membership",)

    class Settings(BlockSettings):
        at_least: float = Field(default=0.5, gt=0.0, le=1.0)

    settings: ClassVar[Mapping[str, Setting]] = {
        "at_least": Setting(
            Words("At least this share says yes", "Τουλάχιστον τόσοι λένε ναι"),
            Words(
                "Stocks with no value that day are not asked.",
                "Τίτλοι χωρίς τιμή εκείνη την ημέρα δεν ρωτώνται.",
            ),
            unit="share",
        )
    }

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        asked = node.inputs["says"]
        condition = asked.block.condition(asked)
        if condition is None or rules.breadth is not None:
            return False
        rules.breadth = {"condition": condition, "at_least": node.settings.at_least}
        return True
