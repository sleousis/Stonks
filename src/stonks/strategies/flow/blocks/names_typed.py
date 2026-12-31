"""A list of names a person typed."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Node, RulesDraft, Setting
from stonks.strategies.flow.choose import ASSET_CLASSES, ChooseFrom, Universe
from stonks.strategies.flow.words import Words


class NamesTyped(ChooseFrom):
    kind = "names.typed"
    place = 20
    name = Words("Stocks you type", "Τίτλοι που γράφετε")
    trade_name = Words("Fixed ticker list", "Σταθερή λίστα συμβόλων")
    sentence = Words(
        "Only the stocks you type. You pick them knowing how they did since, so results look "
        "better than they should.",
        "Μόνο οι τίτλοι που γράφετε. Τους διαλέγετε ξέροντας πώς πήγαν στη συνέχεια, οπότε τα "
        "αποτελέσματα δείχνουν καλύτερα απ' όσο πρέπει.",
    )
    hindsight = Words(
        "Chosen knowing what happened later", "Επιλέχθηκαν γνωρίζοντας τι έγινε αργότερα"
    )

    class Settings(Universe):
        tickers: list[str] = Field(min_length=1)
        made_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")

    settings: ClassVar[Mapping[str, Setting]] = {
        "tickers": Setting(
            Words("Stocks", "Τίτλοι"),
            Words("For example AAPL.US or BTC-USD.CC.", "Για παράδειγμα AAPL.US ή BTC-USD.CC."),
        ),
        "asset_classes": ASSET_CLASSES,
        "made_on": Setting(
            Words("List made on", "Η λίστα έγινε στις"),
            Words(
                "The last day these stocks changed. Stonks writes it.",
                "Η τελευταία μέρα που άλλαξαν οι τίτλοι. Τη γράφει το Stonks.",
            ),
            stamped=True,
        ),
    }

    def stamp(
        self, settings: Mapping[str, Any], before: Mapping[str, Any] | None, today: str
    ) -> dict[str, Any]:
        if before is not None and before.get("tickers") == settings.get("tickers"):
            return {"made_on": before.get("made_on") or today}
        return {"made_on": today}

    def into_rules(self, node: Node, rules: RulesDraft) -> bool:
        rules.universe = {
            "asset_classes": node.settings.asset_classes,
            "tickers": node.settings.tickers,
        }
        return True
