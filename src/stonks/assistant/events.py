"""Vendor-neutral chat events (design: docs/design/assistant-chat.md, section 5.2).

The turn runner speaks these; the API layer's encoder
(:mod:`stonks.api.agui`) turns each into one or more AG-UI events on the
wire. Values of the Stonks-only kinds (status, tool_meta, widget, ...) are
already in their wire shape (camelCase, as in
``web/src/app/api/assistant-events.ts``), because they have no AG-UI
counterpart to map to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ChatEventKind = Literal[
    "run_started",
    "status",
    "step_started",
    "step_finished",
    "reasoning_start",
    "reasoning_delta",
    "reasoning_end",
    "text_start",
    "text_delta",
    "text_end",
    "tool_call_start",
    "tool_call",
    "tool_meta",
    "tool_result",
    "widget",
    "suggested_order",
    "order_status",
    "grounding",
    "notice",
    "outcome",
    "follow_ups",
    "queue",
    "conversation",
    "user_message",
    "reset",
    "heartbeat",
    "usage",
    "tool_progress",
    "plan",
    "stop_ack",
    "paused",
    "interrupt",
    "done",
    "error",
]

#: Kinds that travel as ``CUSTOM stonks.<kind>`` with ``data`` as the value.
CUSTOM_KINDS: frozenset[str] = frozenset(
    {
        "status",
        "tool_meta",
        "widget",
        "suggested_order",
        "order_status",
        "grounding",
        "notice",
        "outcome",
        "follow_ups",
        "queue",
        "conversation",
        "user_message",
        "reset",
        "heartbeat",
        "usage",
        "tool_progress",
        "plan",
        "stop_ack",
        "paused",
    }
)

#: Kinds that end a run (the last event of a run).
TERMINAL_KINDS: frozenset[str] = frozenset({"interrupt", "done", "error"})

Ending = Literal[
    "answered",
    "stopped",
    "length",
    "empty_reasoning",
    "max_steps",
    "loop_detected",
    "repetition_stopped",
    "deadline",
    "interrupted",
    "awaiting_confirm",
    "awaiting_input",
    "paused_update",
    "refused",
]

ErrorCode = Literal[
    "model_offline",
    "model_connect_timeout",
    "model_first_byte_timeout",
    "model_idle_timeout",
    "model_not_found",
    "model_oom",
    "model_overloaded",
    "gpu_busy",
    "invalid_history",
    "turn_deadline",
    "context_overflow",
    "rate_limited",
    "daily_cap",
    "frozen",
    "session_revoked",
    "remote_model",
    "store_busy",
    "not_configured",
    "internal",
]


@dataclass(frozen=True)
class ChatEvent:
    kind: ChatEventKind
    data: dict[str, Any] = field(default_factory=dict[str, Any])
    #: The turn this event belongs to; None for conversation-level events
    #: (queue, order status, conversation changes).
    run_id: str | None = None
