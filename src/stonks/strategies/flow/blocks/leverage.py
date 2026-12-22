"""Liabilities per unit of assets."""

from __future__ import annotations

from stonks.strategies.flow.measure import CompanyFigure
from stonks.strategies.flow.words import Words


class Leverage(CompanyFigure):
    kind = "measure.leverage"
    place = 50
    name = Words(
        "Share it owes",
        "Μερίδιο που χρωστά",
    )
    trade_name = Words(
        "Debt share of assets (leverage)",
        "Μερίδιο χρέους στο ενεργητικό (μόχλευση)",
    )
    sentence = Words(
        "Debts and other liabilities as a share of everything the company owns. 0.6 means 60%.",
        "Χρέη και άλλες υποχρεώσεις ως ποσοστό όσων έχει η εταιρεία. Το 0.6 σημαίνει 60%.",
    )
    subject = Words(
        "The share it owes",
        "Το μερίδιο που χρωστά",
    )
    usual_limit = ("<", 0.6)
