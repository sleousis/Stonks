"""The price at the end of the candle."""

from __future__ import annotations

from stonks.strategies.flow.measure import Measure
from stonks.strategies.flow.questions import PRICE_NOW
from stonks.strategies.flow.words import Words


class Close(Measure):
    kind = "measure.close"
    question = PRICE_NOW
    place = 10
    name = Words(
        "Price",
        "Τιμή",
    )
    trade_name = Words(
        "Close",
        "Κλείσιμο",
    )
    sentence = Words(
        "The price at the end of each candle.",
        "Η τιμή στο τέλος κάθε κεριού.",
    )
    subject = Words(
        "The price",
        "Η τιμή",
    )
