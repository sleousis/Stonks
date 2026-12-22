"""CHAT-MSG-10: an answer saved to the journal keeps its text, its sources
and the as-of time of the data it rests on."""

from __future__ import annotations

from typing import Any

from stonks.assistant.chat_store import MessageRow
from stonks.assistant.journal_note import answer_note


def _row(mid: int, content: str, *, role: str = "assistant", meta: Any = None) -> MessageRow:
    return MessageRow(
        id=mid,
        conversation_id="c1",
        parent_id=None,
        role=role,
        content=content,
        tool_calls=(),
        tool_call_id=None,
        tool_name=None,
        turn_id="t1",
        client_message_id=None,
        status="complete",
        reasoning=None,
        reasoning_ms=None,
        attachments=[],
        context_refs=[],
        meta=meta or {},
        feedback=None,
        feedback_note=None,
        created_at="2026-12-10T09:00:00.000Z",
    )


def _figure(tool: str, key: str, as_of: int | None) -> dict[str, Any]:
    return {
        "text": "1",
        "occurrence": 0,
        "status": "verified",
        "source": {"toolCallId": "x", "tool": tool, "key": key, "asOf": as_of},
    }


def test_the_text_rows_of_one_answer_join_and_tool_rows_are_left_out():
    note = answer_note(
        [
            _row(1, "Let me look."),
            _row(2, '{"cash": 1}', role="tool"),
            _row(3, "AAPL.US closed at 190."),
            _row(4, ""),
        ]
    )
    assert note is not None
    assert note.body == "Let me look.\n\nAAPL.US closed at 190."


def test_sources_are_the_checked_figures_once_each_and_as_of_is_the_newest_data():
    grounding = {
        "figures": [
            _figure("get_prices", "AAPL.US close", 1_765_324_800_000),
            _figure("get_prices", "AAPL.US close", 1_765_324_800_000),
            _figure("get_portfolio", "cash", None),
            {"text": "7", "occurrence": 0, "status": "unverified"},
        ],
        "asOf": {"oldest": 1_765_238_400_000, "newest": 1_765_324_800_000},
    }
    note = answer_note([_row(3, "AAPL.US closed at 190.", meta={"grounding": grounding})])
    assert note is not None
    assert note.sources == [
        {"tool": "get_prices", "key": "AAPL.US close", "as_of": "2025-12-10T00:00:00Z"},
        {"tool": "get_portfolio", "key": "cash", "as_of": None},
    ]
    assert note.as_of == "2025-12-10T00:00:00Z"


def test_without_checked_data_the_as_of_time_is_when_the_answer_was_written():
    note = answer_note([_row(3, "No figures here.")])
    assert note is not None
    assert note.sources == [] and note.as_of == "2026-12-10T09:00:00.000Z"


def test_an_answer_with_no_text_gives_no_note():
    assert answer_note([_row(1, "  "), _row(2, "{}", role="tool")]) is None
