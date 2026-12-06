"""Thinking in the agent loop (docs/requirements/assistant-chat.md,
section 24, CHAT-THINK-*), and an answer the model server drops
(CHAT-MODEL-21)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
import pytest

from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.loop import (
    ANSWER_NOW,
    EMPTY_RETRY,
    NO_ANSWER,
    RESTARTED,
    AgentLoop,
    AssistantEvent,
    think_limit_message,
)
from stonks.assistant.settings import AssistantConfig
from stonks.assistant.store import ConversationStore
from stonks.assistant.tools import ToolBridge, ToolInfo, ToolOutcome
from stonks.store.state import SqliteState


class _NoTools(ToolBridge):
    async def tools(self) -> list[ToolInfo]:
        return []

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        raise AssertionError("no tool runs here")  # pragma: no cover


@pytest.fixture
def store(tmp_path: Path) -> ConversationStore:
    path = tmp_path / "s.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return ConversationStore(lambda: SqliteState(path))


def _run(
    store: ConversationStore,
    scripts: list[Script],
    *,
    thinking: bool,
    answer_now: Any = None,
    **cfg: Any,
) -> tuple[list[AssistantEvent], FakeChatModel, str]:
    conv = store.create("usr_owner", "t")
    model = FakeChatModel(turns=scripts, thinking=thinking, supports_thinking=True)
    config = AssistantConfig(base_url="http://x/v1", **cfg).for_turn(thinking=thinking)
    loop = AgentLoop(model, _NoTools(), store, config, owner_id="usr_owner", answer_now=answer_now)

    async def go() -> list[AssistantEvent]:
        return [e async for e in loop.send(conv.id, "hi")]

    return anyio.run(go), model, conv.id


def _kinds(events: list[AssistantEvent]) -> list[str]:
    return [e.kind for e in events]


def _answer(events: list[AssistantEvent]) -> str:
    return "".join(e.data["delta"] for e in events if e.kind == "text")


def test_thinking_off_never_turns_reasoning_into_the_answer(store: ConversationStore) -> None:
    """CHAT-THINK-2: a model that thinks while off: kept apart and counted."""
    events, _, cid = _run(
        store,
        [Script(text="Fifty-one.", thinking="Let me see", thinks_anyway=True)],
        thinking=False,
    )
    assert _answer(events) == "Fifty-one."
    assert "".join(e.data["delta"] for e in events if e.kind == "thinking") == "Let me see"
    turn = store.turns(cid)[-1]
    assert turn["thinking"] is False and turn["thought_while_off"] is True
    assert turn["reasoning"] == "Let me see" and turn["reasoning_tokens"] == 3


def test_thinking_events_carry_the_step(store: ConversationStore) -> None:
    """CHAT-THINK-8: "Thinking, step 2"."""
    events, _, _ = _run(store, [Script(text="Yes.", thinking="Hmm")], thinking=True)
    first = next(e for e in events if e.kind == "thinking")
    assert first.data == {"delta": "Hmm", "step": 1}


def test_the_reasoning_budget_stops_thinking_and_asks_for_the_answer(
    store: ConversationStore,
) -> None:
    """CHAT-THINK-4: past the budget the same turn answers without thinking."""
    long_thought = " ".join(["word"] * 20)
    events, model, cid = _run(
        store,
        [Script(text="never shown", thinking=long_thought), Script(text="The answer.")],
        thinking=True,
        thinking_max_tokens=16,
    )
    notice = next(e for e in events if e.kind == "notice")
    assert notice.data == {
        "code": "think_limit",
        "message": think_limit_message(60.0),
    }
    assert _answer(events) == "The answer."
    assert len(model.requests) == 2
    assert model.requests[1][2] == 1024  # the second call without thinking
    turn = store.turns(cid)[-1]
    assert turn["think_limit"] is True and turn["reasoning_tokens"] == 16


def test_the_think_time_limit_stops_thinking(store: ConversationStore) -> None:
    """CHAT-THINK-4: think_timeout_seconds."""
    events, _, _ = _run(
        store,
        [Script(text="x", thinking="a b c d e f", think_delay=0.05), Script(text="Done.")],
        thinking=True,
        think_timeout_seconds=0.1,
    )
    notice = next(e for e in events if e.kind == "notice")
    assert notice.data["code"] == "think_limit"
    assert notice.data["message"] == "Thinking stopped at the 0.1 s limit"
    assert _answer(events) == "Done."


def test_answer_now_ends_thinking(store: ConversationStore) -> None:
    """CHAT-THINK-5."""
    pressed = {"now": False}

    def answer_now() -> bool:
        pressed["now"] = True  # pressed as soon as thinking starts
        return True

    events, _, _ = _run(
        store,
        [Script(text="x", thinking="a b c"), Script(text="Right away.")],
        thinking=True,
        answer_now=answer_now,
    )
    notice = next(e for e in events if e.kind == "notice")
    assert notice.data == {"code": "answer_now", "message": ANSWER_NOW}
    assert _answer(events) == "Right away." and pressed["now"]


def test_an_empty_answer_is_asked_again_without_thinking(store: ConversationStore) -> None:
    """CHAT-THINK-6: thinking used all the room; one retry without it."""
    events, model, cid = _run(
        store,
        [Script(text="", thinking="all my tokens"), Script(text="Short answer.")],
        thinking=True,
    )
    notice = next(e for e in events if e.kind == "notice")
    assert notice.data == {"code": "empty_answer_retry", "message": EMPTY_RETRY}
    assert _answer(events) == "Short answer."
    assert model.requests[1][0][-1].content == "hi"  # same history, asked again
    assert store.turns(cid)[-1]["empty_retry"] is True


def test_two_empty_answers_end_in_a_plain_error_never_an_empty_bubble(
    store: ConversationStore,
) -> None:
    """CHAT-THINK-6."""
    events, _, cid = _run(store, [Script(text=""), Script(text="  ")], thinking=True)
    error = next(e for e in events if e.kind == "error")
    assert error.data == {"code": "empty_answer", "message": NO_ANSWER}
    assert _kinds(events)[-1] == "done"
    assert [m.role for m in store.messages(cid)] == ["user"]


def test_each_turn_records_thinking_and_the_first_answer_time(store: ConversationStore) -> None:
    """CHAT-THINK-11 and the median of CHAT-THINK-3."""
    _, _, cid = _run(store, [Script(text="Hello there.", thinking="Hmm ok")], thinking=True)
    turn = store.turns(cid)[-1]
    assert turn["thinking"] is True and turn["reasoning_tokens"] == 2
    assert turn["first_answer_seconds"] is not None and turn["first_answer_seconds"] >= 0
    assert store.first_answer_seconds("fake", thinking=True) == []  # model name, not "fake"
    model_name = AssistantConfig().model_name
    assert len(store.first_answer_seconds(model_name, thinking=True)) == 1


def test_a_dropped_answer_keeps_the_partial_text(store: ConversationStore) -> None:
    """CHAT-MODEL-21: the server restarted mid-answer: the words so far are
    kept, the error says so, nothing is resent."""
    events, model, cid = _run(
        store,
        [Script(text="Partial answer here", drop_after_first_word="connection reset")],
        thinking=False,
    )
    error = next(e for e in events if e.kind == "error")
    assert error.data["code"] == "model_restarted" and error.data["message"] == RESTARTED
    assert len(model.requests) == 1
    stored = [m.content for m in store.messages(cid) if m.role == "assistant"]
    assert stored == ["Partial"]


def test_an_error_before_any_output_stays_a_model_error(store: ConversationStore) -> None:
    events, _, _ = _run(store, [Script(error="refused")], thinking=False)
    assert next(e for e in events if e.kind == "error").data["code"] == "model_error"
