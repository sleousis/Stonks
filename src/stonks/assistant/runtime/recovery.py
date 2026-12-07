"""Startup recovery (design section 6.1, CHAT-FAIL-20).

At server start nothing can still be running: every turn a crash or a
restart left ``running`` becomes ``interrupted``, every tool call it left
open gets a ``cancelled`` answer (valid history), its partial answer is
kept and marked, queue rows left ``starting`` go back to ``queued`` and
their chat's queue is held, so nothing starts by itself after a restart.
"""

from __future__ import annotations

import json

from stonks.assistant.chat_store import ChatStore
from stonks.assistant.events import ChatEvent
from stonks.assistant.runtime.eventlog import EventLog
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.recovery")


def recover(store: ChatStore, events: EventLog) -> int:
    """Close what a previous process left running; how many turns."""
    turns = store.running_turns()
    for turn in turns:
        messages = [m for m in store.all_messages(turn.conversation_id) if m.turn_id == turn.id]
        answered = {m.tool_call_id for m in messages if m.role == "tool"}
        leaf = max((m.id for m in messages), default=None)
        for m in messages:
            if m.status == "streaming":
                store.update_message(m.id, status="interrupted")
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
        store.finish_turn(
            turn.id, status="interrupted", outcome="interrupted", error_code="internal"
        )
        try:
            events.append(
                turn.conversation_id,
                ChatEvent(
                    "done",
                    {"ending": "interrupted", "assistantMessageId": leaf},
                    run_id=turn.id,
                ),
            )
            events.seal_run(turn.conversation_id, turn.id)
        except Exception as exc:  # the log is best effort here
            _log.warning("assistant.recovery_event_failed", error=type(exc).__name__)
    for conversation_id in store.reset_starting():
        store.set_hold(conversation_id, "error")
    if turns:
        _log.warning("assistant.recovered_turns", count=len(turns))
    return len(turns)
