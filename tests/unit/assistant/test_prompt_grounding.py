"""The chat prompt's rules about certainty, sums and currencies
(CHAT-GRND-13, CHAT-GRND-15, CHAT-GRND-18)."""

from __future__ import annotations

from stonks.assistant.prompt import chat_system_prompt


def test_low_confidence_is_said_in_the_first_person_and_unbacked_claims_are_named():
    text = chat_system_prompt()
    assert "in the first person" in text
    assert "I am not sure" in text
    assert "no tool result backs" in text


def test_derived_money_figures_go_through_the_compute_tool():
    assert "compute_figure" in chat_system_prompt()


def test_currencies_are_labelled_and_never_summed():
    text = chat_system_prompt()
    assert "currency code" in text
    assert "Never add figures in different currencies" in text
