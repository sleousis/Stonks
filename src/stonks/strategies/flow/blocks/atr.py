"""The average true range."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from pydantic import Field

from stonks.strategies.flow.base import Setting
from stonks.strategies.flow.measure import LENGTH, Measure, WithPeriod
from stonks.strategies.flow.questions import MOVES
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_PERIOD


class Atr(Measure):
    kind = "measure.atr"
    question = MOVES
    place = 10
    name = Words(
        "Usual move",
        "Συνηθισμένη κίνηση",
    )
    trade_name = Words(
        "Average true range (ATR)",
        "Μέσο πραγματικό εύρος (ATR)",
    )
    sentence = Words(
        "How far the price usually moves in one candle, in money.",
        "Πόσο κινείται συνήθως η τιμή σε ένα κερί, σε χρήμα.",
    )
    subject = Words(
        "The usual move",
        "Η συνηθισμένη κίνηση",
    )

    class Settings(WithPeriod):
        period: int = Field(default=14, ge=1, le=MAX_PERIOD)

    settings: ClassVar[Mapping[str, Setting]] = {"period": LENGTH}
