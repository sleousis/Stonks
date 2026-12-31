"""The shared part of every Choose from block: a list of names and their prices."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.core.types import AssetClass
from stonks.strategies.flow.base import Block, BlockSettings, DataTable, Lane, Setting
from stonks.strategies.flow.questions import WHICH_NAMES, Question
from stonks.strategies.flow.types import FlowType
from stonks.strategies.flow.words import Words

ASSET_CLASSES = Setting(
    Words("Kinds", "Είδη"),
    Words("What kinds of assets it may trade.", "Τι είδους τίτλους μπορεί να συναλλάσσεται."),
    choices={
        "equity": Words("Stocks", "Μετοχές"),
        "crypto": Words("Crypto", "Κρυπτονομίσματα"),
        "commodity": Words("Commodities", "Εμπορεύματα"),
        "bond": Words("Bonds", "Ομόλογα"),
    },
)


class Universe(BlockSettings):
    asset_classes: list[AssetClass] = Field(default_factory=lambda: ["equity"], min_length=1)


class ChooseFrom(Block):
    lane: ClassVar[Lane] = "choose_from"
    question: ClassVar[Question] = WHICH_NAMES
    subject: ClassVar[Words] = Words("This list", "Αυτή η λίστα")
    outputs: ClassVar[tuple[FlowType, ...]] = ("names", "prices")
    #: Who is on the list on each day, and their prices.
    reads: ClassVar[tuple[DataTable, ...]] = ("membership", "bars", "splits", "dividends")

    def meaning(self, settings: Mapping[str, Any], inputs: Mapping[str, str]) -> Any:
        """The order of a list does not change what may trade."""
        sets = {
            k: sorted({str(x) for x in v}) if isinstance(v, list) else v
            for k, v in settings.items()
            if k not in self.stamped
        }
        return super().meaning(sets, inputs)
