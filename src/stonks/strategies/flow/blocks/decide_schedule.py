"""How often the rules decide (REQ-FLOW-BLOCK-6)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from stonks.strategies.flow.base import Block, BlockSettings, Lane, Node, RulesDraft, Setting
from stonks.strategies.flow.questions import WHEN
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.rhythm import Rhythm

#: "The rules decide on the last trading day of the week", for a trace.
RHYTHM_WORDS: dict[str, Words] = {
    "day": Words("at the end of each trading day", "στο τέλος κάθε ημέρας συναλλαγών"),
    "week": Words(
        "on the last trading day of the week", "την τελευταία ημέρα συναλλαγών της εβδομάδας"
    ),
    "month": Words(
        "on the last trading day of the month", "την τελευταία ημέρα συναλλαγών του μήνα"
    ),
}


class DecideSchedule(Block):
    kind = "decide.schedule"
    lane: ClassVar[Lane] = "decide"
    question = WHEN
    place = 30
    name = Words("Decide on set days", "Απόφαση σε ορισμένες μέρες")
    trade_name = Words("Rebalance schedule", "Πρόγραμμα αναπροσαρμογής")
    sentence = Words(
        "Buys and sells by your rules only on the last trading day of the week or month. Stops "
        "act on every candle.",
        "Αγοράζει και πουλά με τους κανόνες σας μόνο την τελευταία ημέρα συναλλαγών της εβδομάδας "
        "ή του μήνα. Τα stop ενεργούν σε κάθε κερί.",
    )
    subject = Words("The schedule", "Το πρόγραμμα")
    outputs: ClassVar[tuple[FlowType, ...]] = ("days",)

    class Settings(BlockSettings):
        every: Rhythm = "month"

    settings: ClassVar[Mapping[str, Setting]] = {
        "every": Setting(
            Words("Decide once a", "Απόφαση μία φορά"),
            Words(
                "Each exchange has its own calendar: a closed Friday moves the week's day to "
                "Thursday.",
                "Κάθε χρηματιστήριο έχει το δικό του ημερολόγιο: μια κλειστή Παρασκευή φέρνει την "
                "ημέρα της εβδομάδας στην Πέμπτη.",
            ),
            choices={
                "day": Words("Day", "Την ημέρα"),
                "week": Words("Week", "Την εβδομάδα"),
                "month": Words("Month", "Τον μήνα"),
            },
        )
    }

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        rules.schedule = node.settings.every
        return True
