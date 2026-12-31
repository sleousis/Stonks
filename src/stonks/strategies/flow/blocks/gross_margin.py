"""Gross profit per unit of sales."""

from __future__ import annotations

from stonks.strategies.flow.measure import CompanyFigure
from stonks.strategies.flow.words import Words


class GrossMargin(CompanyFigure):
    kind = "measure.gross_margin"
    place = 40
    name = Words(
        "Share of sales it keeps",
        "Μερίδιο πωλήσεων που κρατά",
    )
    trade_name = Words(
        "Gross margin",
        "Μικτό περιθώριο",
    )
    sentence = Words(
        "The part of sales left after the cost of what was sold. 0.4 means 40%.",
        "Το μέρος των πωλήσεων που μένει μετά το κόστος όσων πουλήθηκαν. Το 0.4 σημαίνει 40%.",
    )
    subject = Words(
        "The share of sales it keeps",
        "Το μερίδιο πωλήσεων που κρατά",
    )
    usual_limit = (">", 0.4)
