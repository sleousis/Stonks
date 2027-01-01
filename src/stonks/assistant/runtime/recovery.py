"""Startup recovery (design section 6.1, CHAT-FAIL-20).

At server start nothing can still be running: every turn a crash or a
restart left ``running`` becomes ``interrupted``, every tool call it left
open gets a ``cancelled`` answer (valid history), its partial answer is
kept and marked with the ``interrupted`` ending (Retry in the console),
queue rows left ``starting`` go back to ``queued`` and
their chat's queue is held, so nothing starts by itself after a restart.

:func:`close_turn` does the same for one turn while the app serves: its row
says ``running`` but no task works on it (:meth:`AssistantRuntime.sweep`).
"""

from __future__ import annotations

import json
from typing import Literal

from stonks.assistant.chat_store import ChatStore, MessageRow, TurnRow
from stonks.assistant.events import ChatEvent
from stonks.assistant.runtime.eventlog import EventLog
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.recovery")

Ending = Literal["interrupted", "stopped"]


def _mark_interrupted(
    store: ChatStore,
    conversation_id: str,
    turn_id: str,
    messages: list[MessageRow],
    leaf: int | None,
) -> int | None:
    """The turn's last answer carries the ``interrupted`` ending, so a reload
    shows the line and its Retry; a turn with no answer yet gets an empty
    one (CHAT-FAIL-20). The id of the chat's new leaf."""
    answers = [m for m in messages if m.role == "assistant"]
    last_answer = answers[-1] if answers else None
    if last_answer is not None:
        store.update_message(last_answer.id, meta={"ending": "interrupted"})
        return leaf
    return store.add_message(
        conversation_id,
        "assistant",
        "",
        parent_id=leaf,
        turn_id=turn_id,
        status="interrupted",
        meta={"ending": "interrupted"},
        set_leaf=True,
    )


def close_turn(store: ChatStore, events: EventLog, turn: TurnRow, *, ending: Ending) -> None:
    """End a turn row that nothing works on any more. ``interrupted`` leaves
    its Retry line, ``stopped`` is the person's own Stop."""
    messages = [m for m in store.all_messages(turn.conversation_id) if m.turn_id == turn.id]
    answered = {m.tool_call_id for m in messages if m.role == "tool"}
    leaf = max((m.id for m in messages), default=None)
    for m in messages:
        if m.status == "streaming":
            store.update_message(m.id, status=ending)
        for call in m.tool_calls:
            if call.id not in answered:
                leaf = store.add_message(
                    turn.conversation_id,
                    "tool",
                    json.dumps({"ok": False, "error": "cancelled"}),
                    parent_id=leaf,
                    turn_id=turn.id,
                    tool_call_id=call.id,
                    tool_name=call.name,
                    set_leaf=True,
                )
    if ending == "interrupted":
        leaf = _mark_interrupted(store, turn.conversation_id, turn.id, messages, leaf)
    store.finish_turn(
        turn.id,
        status=ending,
        outcome=ending,
        error_code="internal" if ending == "interrupted" else None,
    )
    try:
        events.append(
            turn.conversation_id,
            ChatEvent("done", {"ending": ending, "assistantMessageId": leaf}, run_id=turn.id),
        )
        events.seal_run(turn.conversation_id, turn.id)
    except Exception as exc:  # the log is best effort here
        _log.warning("assistant.recovery_event_failed", error=type(exc).__name__)


def recover(store: ChatStore, events: EventLog) -> int:
    """Close what a previous process left running; how many turns."""
    turns = store.running_turns()
    for turn in turns:
        close_turn(store, events, turn, ending="interrupted")
    for conversation_id in store.reset_starting():
        store.set_hold(conversation_id, "error")
    if turns:
        _log.warning("assistant.recovered_turns", count=len(turns))
    return len(turns)
