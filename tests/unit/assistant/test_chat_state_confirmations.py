"""A draft created, an alert created or a run started each give a
confirmation line with a link to what changed (CHAT-STATE-7). The line is
built from the tool's arguments and result, never from model text."""

from __future__ import annotations

import pytest

from stonks.assistant.catalog import change_summary

CASES = [
    (
        "draft_order",
        {"ticker": "AAPL.US"},
        {"id": "d1"},
        "Suggested an order for AAPL.US",
        "/tickets",
    ),
    ("create_price_alert", {"ticker": "AAPL.US"}, {}, "Created price alert for AAPL.US", "/alerts"),
    ("create_draft", {}, {"name": "Dip"}, "Created strategy draft Dip", "/studio"),
    ("run_backtest", {}, {}, "Started a backtest", "/jobs"),
    ("run_lab", {}, {}, "Started a lab run", "/lab"),
]


@pytest.mark.parametrize(("tool", "args", "result", "summary", "link"), CASES)
def test_each_success_has_a_confirmation_line_with_a_link(
    tool: str, args: dict[str, str], result: dict[str, str], summary: str, link: str
) -> None:
    change = change_summary(tool, args, result)
    assert change is not None
    assert change["summary"] == summary
    assert change["link"] == link


def test_a_read_has_no_confirmation_line() -> None:
    assert change_summary("get_bars", {"ticker": "AAPL.US"}, {"bars": []}) is None
