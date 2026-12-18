"""A plain average of the last candles."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, SOURCE, Measure, WithSource
from stonks.strategies.flow.questions import RISING
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class Sma(Measure):
    kind = "measure.sma"
    question = RISING
    place = 10
    name = Words(
        "Average price",
        "Μέση τιμή",
    )
    trade_name = Words(
        "Moving average (SMA)",
        "Κινητός μέσος όρος (SMA)",
    )
    sentence = Words(
        "The average price over the last candles. A price above it has been rising.",
        "Η μέση τιμή στα τελευταία κεριά. Μια τιμή πάνω από αυτήν ανεβαίνει τελευταία.",
    )
    subject = Words(
        "The average price",
        "Η μέση τιμή",
    )

    class Settings(WithSource):
        period: int = Field(default=50, ge=1, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH, "source": SOURCE}
