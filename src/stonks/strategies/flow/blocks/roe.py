"""Trailing earnings per unit of equity."""

from __future__ import annotations

from stonks.strategies.flow.measure import CompanyFigure
from stonks.strategies.flow.words import Words


class Roe(CompanyFigure):
    kind = "measure.roe"
    place = 30
    name = Words(
        "Profit on the owners' money",
        "Κέρδος στα χρήματα των μετόχων",
    )
    trade_name = Words(
        "Return on equity (ROE)",
        "Απόδοση ιδίων κεφαλαίων (ROE)",
    )
    sentence = Words(
        "Profit of the last 12 months for each unit of shareholder money. 0.15 means 15%.",
        "Κέρδη των τελευταίων 12 μηνών ανά μονάδα χρημάτων των μετόχων. Το 0.15 σημαίνει 15%.",
    )
    subject = Words(
        "The profit on the owners' money",
        "Το κέρδος στα χρήματα των μετόχων",
    )
    usual_limit = (">", 0.15)
