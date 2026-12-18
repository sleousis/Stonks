"""The change of the price over the last candles."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, Measure, WithPeriod
from stonks.strategies.flow.questions import RISING
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class Roc(Measure):
    kind = "measure.roc"
    question = RISING
    place = 30
    name = Words(
        "Change in price",
        "Μεταβολή τιμής",
    )
    trade_name = Words(
        "Rate of change (momentum)",
        "Ρυθμός μεταβολής (momentum)",
    )
    sentence = Words(
        "How much the price changed over the last candles. 0.05 means it rose 5%.",
        "Πόσο άλλαξε η τιμή στα τελευταία κεριά. Το 0.05 σημαίνει ότι ανέβηκε 5%.",
    )
    subject = Words(
        "The change in price",
        "Η μεταβολή της τιμής",
    )
    usual_limit = (">", 0.0)

    class Settings(WithPeriod):
        period: int = Field(default=20, ge=1, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH}
