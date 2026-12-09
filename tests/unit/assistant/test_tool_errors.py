"""Tool failures read as plain sentences in the chat's tool rows (CHAT-TOOL-4)."""

from __future__ import annotations

from stonks.assistant.tools import FORBIDDEN_MESSAGE, friendly_error


def test_a_not_found_drops_the_tool_name_and_the_status_code():
    raw = "Error executing tool get_portfolio: Not found (404): you have no portfolio yet"
    assert friendly_error(raw) == "Not found: you have no portfolio yet"


def test_a_plain_error_keeps_its_words():
    assert friendly_error("the store is busy") == "the store is busy"


def test_a_refusal_still_points_to_the_web_app():
    assert friendly_error("Error executing tool x: Forbidden (403): no") == FORBIDDEN_MESSAGE
