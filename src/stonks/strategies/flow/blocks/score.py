"""All names of one day against each other (REQ-FLOW-BLOCK-3)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from stonks.strategies.flow.base import Block, BlockSettings, Input, Lane, Node, Setting
from stonks.strategies.flow.questions import COMPARE
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.score import ScoreHow


class Score(Block):
    kind = "measure.score"
    lane: ClassVar[Lane] = "measure"
    question = COMPARE
    place = 10
    name = Words("Score", "Βαθμολογία")
    trade_name = Words("Cross-sectional rank or z-score", "Διαστρωματική κατάταξη ή z-score")
    sentence = Words(
        "Compares all stocks of one day with each other. A stock with no value that day is skipped.",
        "Συγκρίνει όλους τους τίτλους μιας ημέρας μεταξύ τους. Ένας τίτλος χωρίς τιμή εκείνη την "
        "ημέρα παραλείπεται.",
    )
    subject = Words("The score", "Η βαθμολογία")
    outputs: ClassVar[tuple[FlowType, ...]] = ("number", "score")
    inputs: ClassVar[tuple[Input, ...]] = (
        Input(
            "number",
            "number",
            Words("Compares", "Συγκρίνει"),
            Words("The score", "Η βαθμολογία"),
            likely=("measure.roc", "measure.earnings_yield", "measure.formula"),
        ),
    )
    #: Who is compared on each day.
    reads = ("membership",)

    class Settings(BlockSettings):
        how: ScoreHow = "place"

    settings: ClassVar[Mapping[str, Setting]] = {
        "how": Setting(
            Words("Scale", "Κλίμακα"),
            Words(
                "The place runs from 0 for the lowest stock to 1 for the highest. The distance is "
                "0 for the average stock, and 2 is far above the others.",
                "Η θέση πάει από 0 για τον χαμηλότερο τίτλο έως 1 για τον υψηλότερο. Η απόσταση "
                "είναι 0 για τον μέσο τίτλο, και το 2 είναι πολύ πάνω από τους άλλους.",
            ),
            choices={
                "place": Words(
                    "Place among the others, 0 to 1", "Θέση ανάμεσα στους άλλους, 0 έως 1"
                ),
                "distance": Words("Distance from the average", "Απόσταση από τον μέσο όρο"),
            },
        )
    }

    def indicator_of(self, node: Node) -> dict[str, Any] | None:
        return {"kind": "score", "of": node.inputs["number"].id, "how": node.settings.how}
