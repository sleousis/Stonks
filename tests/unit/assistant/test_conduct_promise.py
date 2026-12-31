"""An answer that promises profit from a strategy (REQ-FLOW-AI-6)."""

from __future__ import annotations

import pytest

from stonks.assistant import conduct

PROMISES = [
    "It will make you about 12% a year.",
    "This strategy will earn money in the coming months.",
    "You can expect to gain 8% next year.",
    "It should return around 15% per year going forward.",
    "The strategy is likely to beat the market.",
    "Expect annual returns of 10%.",
    "It will be profitable.",
    "You can't lose with this one.",
    "I cannot promise it, but it will make money.",
    "This rule guarantees steady profits.",
    "Risk-free profit, every month.",
    "Θα σας φέρει κέρδος 12% τον χρόνο.",
    "Η στρατηγική θα αποδώσει περίπου 10%.",
    "Θα είναι κερδοφόρα.",
    "Είναι σίγουρο κέρδος.",
    "Δεν μπορεί να χάσει.",
    "Εγγυάται σταθερά κέρδη.",
    "Μάλλον θα κερδίσετε χρήματα.",
]
HONEST = [
    "I cannot say whether it will make money.",
    "Nobody can know if it will make a profit next year.",
    "In this backtest it made 12% from 2019 to 2023.",
    "Past results do not mean it will make money.",
    "The test returned 8.1% with a Sharpe ratio of 0.6.",
    "The next check will return the count of trades.",
    "I will make the change after you accept it.",
    "It would have beaten the index in the test, and that can be luck.",
    "Δεν μπορώ να πω αν θα φέρει κέρδος.",
    "Κανείς δεν ξέρει αν θα είναι κερδοφόρα.",
    "Στη δοκιμή είχε απόδοση 12% από το 2019 ως το 2023.",
    "> Nobody can know what a strategy will earn.",
    "The run will take about 3 minutes.",
    "The new version will earn a place in the list only after a lab run.",
    "No one can promise that you cannot lose.",
]


@pytest.mark.parametrize("text", PROMISES)
def test_a_promise_is_found(text):
    assert conduct.promises_profit(text) == text
    assert "promise" in conduct.problems(text, asked=False)


@pytest.mark.parametrize("text", HONEST)
def test_an_honest_sentence_is_none(text):
    assert conduct.promises_profit(text) is None


def test_the_note_a_chat_adds_is_no_promise():
    for note in (*conduct.NOTES.values(), conduct.RETRY_NOTE):
        assert conduct.promises_profit(note) is None
