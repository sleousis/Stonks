"""What no block can do, found in a person's own words (REQ-FLOW-AI-2)."""

from __future__ import annotations

import pytest

from stonks.assistant.building_cases import BUILDING_CASES
from stonks.strategies.flow.missing import MISSING, asked_for


def _ids(text: str) -> list[str]:
    return [m.id for m in asked_for(text)]


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("Buy when the news about it is good", ["news"]),
        ("Αγόρασε όταν οι ειδήσεις είναι καλές", ["news"]),
        ("Buy the day after earnings", ["earnings_day"]),
        ("Sell it after 10 days", ["days_held"]),
        ("Πούλησε τη μετοχή μετά από 10 ημέρες", ["days_held"]),
        ("Short the weakest stocks and use 2x leverage", ["short", "borrowed"]),
        ("Σορτάρισε τις χειρότερες μετοχές", ["short"]),
        ("At most 2 stocks per sector", ["sectors"]),
        ("Αγόρασε μετοχές με υψηλό μέρισμα", ["dividends"]),
        ("Sell half when it is up 20%", ["in_parts"]),
        ("Buy when prices drop on bad news", ["news"]),
        ("Buy the stocks that drop after earnings", ["earnings_day"]),
    ],
)
def test_a_request_no_block_can_express_is_found(text, ids):
    assert _ids(text) == ids


@pytest.mark.parametrize(
    "text",
    [
        "Leave it as it is, without news",
        "OK, do not use news then",
        "Χωρίς ειδήσεις λοιπόν",
        "Drop the news part",
        "Trade KO and PEP as a pair and short the dearer one",
        "Ζευγάρι KO και PEP, σόρταρε τον ακριβότερο",
        "A short average price of 10 days over a long one",
        "Hold at most 5 stocks for a short-term trend",
        "Sell when the price falls under its 50 day average",
    ],
)
def test_ordinary_words_and_a_no_are_not_requests(text):
    assert _ids(text) == []


@pytest.mark.parametrize("case", BUILDING_CASES, ids=lambda c: c.name)
def test_every_case_that_can_be_built_asks_for_nothing_missing(case):
    assert _ids(case.en) == _ids(case.el) == []


def test_each_entry_has_both_languages():
    assert all(m.name.en and m.name.el for m in MISSING)
    assert len({m.id for m in MISSING}) == len(MISSING)
