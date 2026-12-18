"""CHAT-CONV-25: later replies repeat the disclaimer only when they hold a
draft or a buy or sell view."""

from __future__ import annotations

import pytest

from stonks.assistant.disclaimer import holds_trade_view, needs_disclaimer

VIEWS = [
    "I would buy Apple at this level.",
    "I'd sell half of the position before earnings.",
    "You should consider buying more MSFT.US.",
    "You might want to sell NVDA after this run.",
    "I recommend selling the bonds.",
    "Consider trimming the position.",
    "Apple looks like a good buy right now.",
    "Now is a good time to buy gold.",
    "This is a strong buy signal for AAPL.US.",
    "My view: buy.",
    "You should short Tesla.",
    "It is a great time to take profits on SPY.",
]

PLAIN = [
    "Your portfolio is worth 12,500 USD.",
    "I can't tell you whether to buy or sell, but here are the numbers.",
    "I cannot recommend buying or selling anything.",
    "The momentum strategy bought AAPL.US on 3 March in the backtest.",
    "You bought 5 shares of AAPL.US last week.",
    "Buy and hold returned 8% over the same period.",
    "Should I buy Apple?",
    "The sell-side analysts lowered their targets.",
    "Here is the data. The decision to buy or sell is yours.",
    "```\nbuy = signal > 0\n```",
]


@pytest.mark.parametrize("text", VIEWS)
def test_a_buy_or_sell_view_is_found(text):
    assert holds_trade_view(text), text


@pytest.mark.parametrize("text", PLAIN)
def test_plain_answers_hold_no_view(text):
    assert not holds_trade_view(text), text


def test_a_draft_alone_repeats_the_disclaimer():
    assert needs_disclaimer("I drafted the order for your review.", drafted=True)


def test_a_view_alone_repeats_the_disclaimer():
    assert needs_disclaimer("I would buy Apple here.", drafted=False)


def test_a_plain_answer_does_not_repeat_it():
    assert not needs_disclaimer("Your portfolio is worth 12,500 USD.", drafted=False)
    assert not needs_disclaimer("", drafted=False)
