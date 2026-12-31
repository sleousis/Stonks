"""How much was traded."""

from __future__ import annotations

from stonks.strategies.flow.measure import Measure
from stonks.strategies.flow.questions import PRICE_NOW
from stonks.strategies.flow.words import Words


class Volume(Measure):
    kind = "measure.volume"
    question = PRICE_NOW
    place = 20
    name = Words(
        "Number of shares traded",
        "Πλήθος μετοχών που άλλαξαν χέρια",
    )
    trade_name = Words(
        "Volume",
        "Όγκος",
    )
    sentence = Words(
        "How many shares changed hands in each candle.",
        "Πόσες μετοχές άλλαξαν χέρια σε κάθε κερί.",
    )
    subject = Words(
        "The number of shares traded",
        "Το πλήθος μετοχών που άλλαξαν χέρια",
    )
