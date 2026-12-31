"""Trailing earnings per unit of market value."""

from __future__ import annotations

from stonks.strategies.flow.measure import CompanyFigure
from stonks.strategies.flow.words import Words


class EarningsYield(CompanyFigure):
    kind = "measure.earnings_yield"
    place = 10
    name = Words(
        "Profit for the price",
        "Κέρδος ως προς την τιμή",
    )
    trade_name = Words(
        "Earnings yield",
        "Απόδοση κερδών",
    )
    sentence = Words(
        "Profit of the last 12 months for each unit of market value. 0.05 means 5%, and higher is cheaper.",
        "Κέρδη των τελευταίων 12 μηνών ανά μονάδα αξίας στην αγορά. Το 0.05 σημαίνει 5%, και όσο πιο ψηλά τόσο πιο φθηνή.",
    )
    subject = Words(
        "The profit for the price",
        "Το κέρδος ως προς την τιμή",
    )
    usual_limit = (">", 0.05)
