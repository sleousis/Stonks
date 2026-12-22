"""CHAT-A11Y-25: the model answers in the person's language, while the
console's own words and the widgets come from the console catalogue."""

from __future__ import annotations

from stonks.assistant.prompt import CHAT_RULES, chat_system_prompt


def _words(text: str) -> str:
    return " ".join(text.split())


def test_the_chat_rules_say_to_answer_in_the_persons_language():
    assert "language the person writes in" in _words(CHAT_RULES)
    assert "language the person writes in" in _words(chat_system_prompt("Today is 2026-12-15."))


def test_tickers_and_tool_names_stay_as_they_are():
    # A Greek answer still names AAPL.US and get_portfolio as they are written.
    assert "tickers, tool names and figures as they are" in _words(CHAT_RULES)
