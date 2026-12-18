"""Wilder RSI of the closes."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, Measure, WithPeriod
from stonks.strategies.flow.questions import FALLEN
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class Rsi(Measure):
    kind = "measure.rsi"
    question = FALLEN
    place = 10
    name = Words(
        "How hard it fell or rose",
        "Πόσο απότομα έπεσε ή ανέβηκε",
    )
    trade_name = Words(
        "RSI (relative strength index)",
        "RSI (δείκτης σχετικής ισχύος)",
    )
    sentence = Words(
        "A number from 0 to 100. Under 30 means the price fell hard, over 70 that it rose hard.",
        "Ένας αριθμός από 0 έως 100. Κάτω από 30 σημαίνει ότι η τιμή έπεσε απότομα, πάνω από 70 ότι ανέβηκε απότομα.",
    )
    subject = Words(
        "RSI",
        "Το RSI",
    )
    usual_limit = ("<", 30.0)

    class Settings(WithPeriod):
        period: int = Field(default=14, ge=2, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH}
