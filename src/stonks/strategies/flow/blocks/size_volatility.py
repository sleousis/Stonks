"""More money in calm stocks, less in restless ones."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Node, Setting
from stonks.strategies.flow.own_size import OWN_SIZE_SETTINGS, OwnSize, OwnSizeSettings
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class SizeVolatility(OwnSize):
    kind = "size.volatility"
    place = 60
    name = Words("By how much it swings", "Ανάλογα με το πόσο κινείται")
    trade_name = Words("Volatility targeting", "Στόχος μεταβλητότητας")
    sentence = Words(
        "Puts more money in calm stocks and less in restless ones, so each adds about the same "
        "swing.",
        "Βάζει περισσότερα χρήματα στους ήρεμους τίτλους και λιγότερα στους ανήσυχους, ώστε "
        "καθένας να προσθέτει περίπου την ίδια διακύμανση.",
    )
    reads = ("bars", "splits", "dividends")

    class Settings(OwnSizeSettings):
        swing: float = Field(default=0.03, gt=0.0, le=1.0)
        period: int = Field(default=20, ge=2, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {
        "swing": Setting(
            Words(
                "Swing each stock adds in a year", "Διακύμανση που προσθέτει κάθε τίτλος τον χρόνο"
            ),
            Words(
                "With 3%, a stock that swings 30% a year gets 10% of the money.",
                "Με 3%, ένας τίτλος που κινείται 30% τον χρόνο παίρνει το 10% των χρημάτων.",
            ),
            unit="share",
        ),
        "period": Setting(
            Words("Measured over", "Μετρημένη σε"),
            Words(
                "How many candles it looks back over. A stock with fewer is not bought.",
                "Πόσα κεριά πίσω κοιτάζει. Ένας τίτλος με λιγότερα δεν αγοράζεται.",
            ),
            unit="candles",
        ),
        **OWN_SIZE_SETTINGS,
    }

    def own(self, node: Node) -> dict[str, Any]:
        s = node.settings
        return {"kind": "volatility", "swing": s.swing, "period": s.period}
