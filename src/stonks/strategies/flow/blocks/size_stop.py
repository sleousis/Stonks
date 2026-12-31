"""The same loss from each stock if its stop sells it."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Node, Setting, SettingProblem
from stonks.strategies.flow.document import FlowBlock
from stonks.strategies.flow.own_size import OWN_SIZE_SETTINGS, OwnSize, OwnSizeSettings
from stonks.strategies.flow.words import Words

#: The settings of Hold that are a stop below the price.
_STOPS = ("stop_loss", "trail_by_volatility", "trail_by_moves")


class SizeStop(OwnSize):
    kind = "size.stop"
    place = 70
    name = Words("By the stop", "Ανάλογα με το stop")
    trade_name = Words("Fixed risk per trade", "Σταθερό ρίσκο ανά συναλλαγή")
    sentence = Words(
        "Sizes each buy so that its stop would cost about the same part of the portfolio. A price "
        "can fall through a stop, so a loss can be larger.",
        "Μετρά κάθε αγορά ώστε το stop της να κοστίζει περίπου το ίδιο μέρος του χαρτοφυλακίου. "
        "Μια τιμή μπορεί να προσπεράσει το stop, οπότε η ζημιά μπορεί να είναι μεγαλύτερη.",
    )

    class Settings(OwnSizeSettings):
        risk: float = Field(default=0.01, gt=0.0, le=0.1)

    settings: ClassVar[Mapping[str, Setting]] = {
        "risk": Setting(
            Words("Lose about this much at the stop", "Περίπου τόση ζημιά στο stop"),
            Words(
                "With 1% and a stop 8% below the price, a stock gets 12.5% of the money.",
                "Με 1% και stop 8% κάτω από την τιμή, ένας τίτλος παίρνει το 12,5% των χρημάτων.",
            ),
            unit="share",
        ),
        **OWN_SIZE_SETTINGS,
    }

    def own(self, node: Node) -> dict[str, Any]:
        return {"kind": "stop", "risk": node.settings.risk}

    def problems_behind(
        self, settings: Mapping[str, Any], sources: Mapping[str, FlowBlock]
    ) -> Iterator[SettingProblem]:
        yield from super().problems_behind(settings, sources)
        hold = sources.get("picks")
        if hold is None or hold.kind != "decide.hold":
            return
        if all(hold.set.get(name) is None for name in _STOPS):
            yield SettingProblem(
                "in.picks",
                Words(
                    "Hold has no stop, so there is nothing to size the buys by.",
                    "Η Κράτηση δεν έχει stop, οπότε δεν υπάρχει κάτι για να μετρηθούν οι αγορές.",
                ),
                Words("Sell after a fall of 8%.", "Πώληση μετά από πτώση 8%."),
                {"stop_loss": 0.08},
                on="picks",
            )
