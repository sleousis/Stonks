"""The lowest low before this candle."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, Measure, WithPeriod
from stonks.strategies.flow.questions import NEW_EXTREME
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class DonchianLow(Measure):
    kind = "measure.donchian_low"
    question = NEW_EXTREME
    place = 20
    name = Words(
        "Lowest price so far",
        "Χαμηλότερη τιμή ως τώρα",
    )
    trade_name = Words(
        "Donchian low",
        "Χαμηλό Donchian",
    )
    sentence = Words(
        "The lowest price of the last candles, without this one. A price under it is a new low.",
        "Η χαμηλότερη τιμή των τελευταίων κεριών, χωρίς το τρέχον. Μια τιμή κάτω από αυτήν είναι νέο χαμηλό.",
    )
    subject = Words(
        "The lowest price so far",
        "Η χαμηλότερη τιμή ως τώρα",
    )

    class Settings(WithPeriod):
        period: int = Field(default=10, ge=1, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH}
