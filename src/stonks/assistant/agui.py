"""The AG-UI encoder: chat events on the wire (design section 5).

One hand-written mapping from the assistant's vendor-neutral
:class:`~stonks.assistant.events.ChatEvent` to AG-UI events, as typed in
``web/src/app/api/assistant-events.ts``. No AG-UI package: the mapping is
small and a package would only add pydantic and zod ties.

- :func:`to_agui` turns one chat event into one or more wire events
  (without ``seq`` and ``timestamp``, which the event log adds).
- :func:`sse_frame` writes one stored wire event as an SSE frame with
  ``id: <seq>``; :func:`heartbeat_frame` writes a heartbeat with no id, so
  it never moves ``Last-Event-ID``.
"""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant.events import CUSTOM_KINDS, ChatEvent
from stonks.core.finite import finite

Wire = dict[str, Any]


def _with_run(event: ChatEvent, body: Wire) -> Wire:
    if event.run_id is not None and "runId" not in body:
        body["runId"] = event.run_id
    return body


def _pick(data: Wire, *keys: str) -> Wire:
    """The optional fields of ``data`` that are set (new fields stay off the
    wire when unknown, so older clients see the same events)."""
    return {k: data[k] for k in keys if data.get(k) is not None}


def to_agui(event: ChatEvent, thread_id: str) -> list[Wire]:
    """The AG-UI events for one chat event, in order."""
    d = event.data
    kind = event.kind
    out: list[Wire]
    if kind in CUSTOM_KINDS:
        out = [{"type": "CUSTOM", "name": f"stonks.{kind}", "value": d}]
    elif kind == "run_started":
        run_input: Wire = {"userMessageId": d["userMessageId"], "kind": d.get("kind", "message")}
        if d.get("parentRunId"):
            run_input["parentRunId"] = d["parentRunId"]
        out = [
            {
                "type": "RUN_STARTED",
                "threadId": thread_id,
                "runId": event.run_id,
                "input": run_input,
            }
        ]
    elif kind in ("step_started", "step_finished"):
        out = [{"type": kind.upper(), "stepName": d["stepName"]}]
    elif kind == "reasoning_start":
        mid = d["messageId"]
        extra = _pick(d, "segment")
        out = [
            {"type": "REASONING_START", "messageId": mid, **extra},
            {"type": "REASONING_MESSAGE_START", "messageId": mid, **extra},
        ]
    elif kind == "reasoning_delta":
        out = [
            {"type": "REASONING_MESSAGE_CONTENT", "messageId": d["messageId"], "delta": d["delta"]}
        ]
    elif kind == "reasoning_end":
        mid = d["messageId"]
        extra = _pick(d, "segment", "durationMs", "tokens")
        out = [
            {"type": "REASONING_MESSAGE_END", "messageId": mid, **extra},
            {"type": "REASONING_END", "messageId": mid, **extra},
        ]
    elif kind == "text_start":
        out = [{"type": "TEXT_MESSAGE_START", "messageId": d["messageId"], "role": "assistant"}]
    elif kind == "text_delta":
        out = [{"type": "TEXT_MESSAGE_CONTENT", "messageId": d["messageId"], "delta": d["delta"]}]
    elif kind == "text_end":
        out = [{"type": "TEXT_MESSAGE_END", "messageId": d["messageId"]}]
    elif kind == "tool_call_start":
        # sent as soon as the model's stream names the call (before its done line)
        out = [
            {
                "type": "TOOL_CALL_START",
                "toolCallId": d["toolCallId"],
                "toolCallName": d["toolCallName"],
                "parentMessageId": d["parentMessageId"],
            }
        ]
    elif kind == "tool_call":
        call_id = d["toolCallId"]
        start: list[Wire] = (
            []
            if d.get("startSent")
            else [
                {
                    "type": "TOOL_CALL_START",
                    "toolCallId": call_id,
                    "toolCallName": d["toolCallName"],
                    "parentMessageId": d["parentMessageId"],
                }
            ]
        )
        out = [
            *start,
            {
                "type": "TOOL_CALL_ARGS",
                "toolCallId": call_id,
                # the whole JSON in one delta
                "delta": json.dumps(d.get("arguments") or {}, sort_keys=True, default=str),
            },
            {"type": "TOOL_CALL_END", "toolCallId": call_id},
        ]
    elif kind == "tool_result":
        out = [
            {
                "type": "TOOL_CALL_RESULT",
                "messageId": d["messageId"],
                "toolCallId": d["toolCallId"],
                "content": d["content"],
                "role": "tool",
            }
        ]
    elif kind == "interrupt":
        out = [
            {
                "type": "RUN_FINISHED",
                "threadId": thread_id,
                "runId": event.run_id,
                "outcome": "interrupt",
                "interrupts": d["interrupts"],
                "result": {
                    "ending": d.get("ending", "awaiting_confirm"),
                    "assistantMessageId": d.get("assistantMessageId"),
                },
                **_pick(d, "usage"),
            }
        ]
    elif kind == "done":
        out = [
            {
                "type": "RUN_FINISHED",
                "threadId": thread_id,
                "runId": event.run_id,
                "outcome": "success",
                "result": {
                    "ending": d.get("ending", "answered"),
                    "assistantMessageId": d.get("assistantMessageId"),
                },
                **_pick(d, "usage"),
            }
        ]
    elif kind == "error":
        body: Wire = {
            "type": "RUN_ERROR",
            "message": d["message"],
            "code": d["code"],
            "partialKept": bool(d.get("partialKept", False)),
        }
        if d.get("retryAfterMs") is not None:
            body["retryAfterMs"] = int(d["retryAfterMs"])
        body.update(_pick(d, "usage"))
        out = [body]
    else:  # pragma: no cover - the Literal covers every kind
        raise ValueError(f"unknown chat event kind {kind!r}")
    return [_with_run(event, body) for body in out]


def sse_frame(wire: Wire) -> str:
    """One stored event as an SSE frame. No ``event:`` field (AG-UI). An
    event with no ``seq`` (a reset) has no id, so it never moves Last-Event-ID."""
    try:
        data = json.dumps(wire, separators=(",", ":"), default=str, allow_nan=False)
    except ValueError:  # NaN or Infinity in a tool result: null (REQ-API-CORE-15)
        data = json.dumps(finite(wire), separators=(",", ":"), default=str, allow_nan=False)
    if "seq" not in wire:
        return f"data: {data}\n\n"
    return f"id: {wire['seq']}\ndata: {data}\n\n"


def heartbeat_frame(server_time_ms: int) -> str:
    """A heartbeat: no ``id``, no ``seq``, so ``Last-Event-ID`` stays put."""
    body = {
        "type": "CUSTOM",
        "name": "stonks.heartbeat",
        "value": {"serverTime": server_time_ms},
        "timestamp": server_time_ms,
    }
    return f"data: {json.dumps(body, separators=(',', ':'))}\n\n"
