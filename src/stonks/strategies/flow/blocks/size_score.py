"""More money in the stocks with the better score."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from stonks.strategies.flow.base import Input, Node, Setting
from stonks.strategies.flow.own_size import OWN_SIZE_SETTINGS, PICKS, OwnSize, OwnSizeSettings
from stonks.strategies.flow.words import Words


class SizeScore(OwnSize):
    kind = "size.score"
    place = 80
    name = Words("By score", "Ανάλογα με τη βαθμολογία")
    trade_name = Words("Signal weighting", "Στάθμιση κατά σήμα")
    sentence = Words(
        "Splits the money of each day's buys by a score. A higher score gets more.",
        "Μοιράζει τα χρήματα των αγορών κάθε ημέρας με μια βαθμολογία. Η υψηλότερη παίρνει "
        "περισσότερα.",
    )
    inputs: ClassVar[tuple[Input, ...]] = (
        PICKS,
        Input(
            "score",
            "score",
            Words("Split by", "Μοιρασιά κατά"),
            Words("The score to split by", "Η βαθμολογία της μοιρασιάς"),
            likely=("measure.score",),
        ),
    )

    Settings = OwnSizeSettings
    settings: ClassVar[Mapping[str, Setting]] = OWN_SIZE_SETTINGS

    def own(self, node: Node) -> dict[str, Any]:
        return {"kind": "score", "by": node.inputs["score"].id}
