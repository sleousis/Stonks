"""The highest high before this candle."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, Measure, WithPeriod
from stonks.strategies.flow.questions import NEW_EXTREME
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class DonchianHigh(Measure):
    kind = "measure.donchian_high"
    question = NEW_EXTREME
    place = 10
    name = Words(
        "Highest price so far",
        "Υψηλότερη τιμή ως τώρα",
    )
    trade_name = Words(
        "Donchian high",
        "Υψηλό Donchian",
    )
    sentence = Words(
        "The highest price of the last candles, without this one. A price above it is a new high.",
        "Η υψηλότερη τιμή των τελευταίων κεριών, χωρίς το τρέχον. Μια τιμή πάνω από αυτήν είναι νέο υψηλό.",
    )
    subject = Words(
        "The highest price so far",
        "Η υψηλότερη τιμή ως τώρα",
    )

    class Settings(WithPeriod):
        period: int = Field(default=20, ge=1, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH}
