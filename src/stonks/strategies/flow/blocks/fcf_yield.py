"""Trailing free cash flow per unit of market value."""

from __future__ import annotations

from stonks.strategies.flow.measure import CompanyFigure
from stonks.strategies.flow.words import Words


class FcfYield(CompanyFigure):
    kind = "measure.fcf_yield"
    place = 20
    name = Words(
        "Spare cash for the price",
        "Ελεύθερα μετρητά ως προς την τιμή",
    )
    trade_name = Words(
        "Free cash flow yield",
        "Απόδοση ελεύθερων ταμειακών ροών",
    )
    sentence = Words(
        "Cash left after investments over the last 12 months for each unit of market value. 0.05 means 5%.",
        "Μετρητά που έμειναν μετά τις επενδύσεις στους τελευταίους 12 μήνες, ανά μονάδα αξίας στην αγορά. Το 0.05 σημαίνει 5%.",
    )
    subject = Words(
        "The spare cash for the price",
        "Ο λόγος ελεύθερων μετρητών προς τιμή",
    )
    usual_limit = (">", 0.05)
