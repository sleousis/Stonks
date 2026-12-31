"""The names the daily trading run trades, by asset class."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from stonks.strategies.flow.base import Node, RulesDraft, Setting
from stonks.strategies.flow.choose import ASSET_CLASSES, ChooseFrom, Universe
from stonks.strategies.flow.words import Words


class NamesDailyRun(ChooseFrom):
    kind = "names.daily_run"
    place = 10
    name = Words("Stocks traded daily", "Τίτλοι των καθημερινών συναλλαγών")
    trade_name = Words("Trading universe", "Σύμπαν συναλλαγών")
    sentence = Words(
        "Everything the daily trading run trades, of the kinds you pick.",
        "Όλα όσα συναλλάσσεται ο καθημερινός κύκλος συναλλαγών, από τα είδη που επιλέγετε.",
    )
    Settings = Universe
    settings: ClassVar[Mapping[str, Setting]] = {"asset_classes": ASSET_CLASSES}

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        rules.universe = {"asset_classes": node.settings.asset_classes}
        return True
