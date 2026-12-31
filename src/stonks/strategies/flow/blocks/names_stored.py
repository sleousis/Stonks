"""A stored universe: its members as of each day (REQ-FLOW-BLOCK-19, -20)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Node, RulesDraft, Setting
from stonks.strategies.flow.choose import ASSET_CLASSES, ChooseFrom, Universe
from stonks.strategies.flow.words import Words


class NamesStored(ChooseFrom):
    kind = "names.stored"
    place = 15
    name = Words("A stored list", "Μια αποθηκευμένη λίστα")
    trade_name = Words("Universe", "Σύμπαν τίτλων")
    sentence = Words(
        "The members of a universe as they were on each day, stocks that left later included. The "
        "daily trading run scores the strategy over this list too.",
        "Τα μέλη ενός σύμπαντος όπως ήταν κάθε ημέρα, μαζί με όσα έφυγαν αργότερα. Και ο "
        "καθημερινός κύκλος συναλλαγών βαθμολογεί τη στρατηγική σε αυτή τη λίστα.",
    )

    class Settings(Universe):
        universe: str = Field(min_length=1, max_length=64)

    settings: ClassVar[Mapping[str, Setting]] = {
        "universe": Setting(
            Words("The list", "Η λίστα"),
            Words(
                "A universe from the Universes page.", "Ένα σύμπαν από τη σελίδα με τα σύμπαντα."
            ),
        ),
        "asset_classes": ASSET_CLASSES,
    }

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        rules.universe = {
            "asset_classes": node.settings.asset_classes,
            "universe_id": node.settings.universe,
        }
        return True
