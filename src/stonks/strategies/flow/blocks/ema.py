"""An average that counts new candles more."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, SOURCE, Measure, WithSource
from stonks.strategies.flow.questions import RISING
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class Ema(Measure):
    kind = "measure.ema"
    question = RISING
    place = 20
    name = Words(
        "Average price, newer days count more",
        "Μέση τιμή με βάρος στις πρόσφατες μέρες",
    )
    trade_name = Words(
        "Exponential moving average (EMA)",
        "Εκθετικός κινητός μέσος όρος (EMA)",
    )
    sentence = Words(
        "An average price that counts the newest candles more, so it turns sooner.",
        "Μια μέση τιμή που μετρά περισσότερο τα νεότερα κεριά, οπότε στρίβει νωρίτερα.",
    )
    subject = Words(
        "The weighted average price",
        "Η σταθμισμένη μέση τιμή",
    )

    class Settings(WithSource):
        period: int = Field(default=20, ge=1, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH, "source": SOURCE}
