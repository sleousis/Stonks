"""The golden AG-UI cases: one per event kind and custom name, plus whole runs.

``test_agui_encoder.py`` checks the encoder against the JSON files in
``tests/fixtures/assistant/agui/`` that these cases wrote; the console's
``chat-state.spec.ts`` replays the same files' ``wire`` lists. Regenerate
after a deliberate contract change with
``STONKS_REGEN_AGUI=1 uv run pytest tests/unit/assistant/test_agui_encoder.py``.
"""

from __future__ import annotations

from typing import Any

THREAD = "cnv_0123456789abcdef"
RUN = "trn_00112233aabbccdd"
T0 = 1_765_000_000_000

Case = dict[str, Any]


def ev(kind: str, data: dict[str, Any] | None = None, run: str | None = RUN) -> dict[str, Any]:
    return {"kind": kind, "runId": run, "data": data or {}}


SUGGESTED_ORDER: dict[str, Any] = {
    "draftId": "odr_5f2a",
    "toolCallId": "call_3",
    "stamp": "PAPER",
    "side": "buy",
    "quantity": 10,
    "ticker": "AAPL.US",
    "instrumentName": "Apple Inc",
    "orderType": "limit",
    "limit": 190.5,
    "lastClose": 191.2,
    "distancePct": -0.37,
    "quoteAsOf": T0 - 3_600_000,
    "notional": 1905.0,
    "instrumentCurrency": "USD",
    "baseCurrency": "EUR",
    "convertedNotional": 1752.6,
    "fxRateDate": "2026-12-04",
    "capCurrency": "EUR",
    "maxOrderNotional": 5000.0,
    "remainingDayNotional": 18247.4,
    "portfolioId": "pf_default",
    "portfolioName": "Paper book",
    "expiresAt": T0 + 86_400_000,
    "firstExecution": {
        "exchangeTime": "2026-12-07T09:30:00-05:00",
        "localTime": "2026-12-07T15:30:00+01:00",
        "extendedHours": False,
    },
    "risk": {"passed": True, "checks": [{"name": "max_order_notional", "ok": True}]},
    "haltStatus": "none",
    "sessionWarning": None,
    "waitingForTradingRun": False,
    "submitWindowOpensAt": None,
    "status": "pending",
    "sources": ["call_1", "call_2"],
}

GROUNDING: dict[str, Any] = {
    "messageId": 12,
    "state": "checked",
    "figures": [
        {
            "text": "191.20",
            "occurrence": 0,
            "status": "verified",
            "source": {
                "toolCallId": "call_1",
                "tool": "get_prices",
                "key": "AAPL.US",
                "asOf": T0 - 3_600_000,
                "ticker": "AAPL.US",
                "field": "close",
                "measure": {"id": "close", "label": "Close"},
                "day": "2025-12-05",
                "value": 191.2,
                "currency": "USD",
                "unit": "money",
            },
        },
        {"text": "12%", "occurrence": 0, "status": "unverified"},
        {
            "text": "28.4",
            "occurrence": 0,
            "status": "unverified",
            "source": {
                "toolCallId": "call_1",
                "tool": "get_fundamentals",
                "key": "AAPL.US",
                "asOf": T0 - 7_200_000,
                "ticker": "AAPL.US",
                "field": "pe_ratio",
                "measure": {"id": "pe", "label": "P/E"},
                "value": 28.4,
                "unit": "ratio",
            },
            "mismatch": {"on": "measure", "said": "price"},
        },
        {
            "text": "€1,240",
            "occurrence": 0,
            "status": "not_from_stonks",
            "computable": {"kind": "pnl", "args": {"portfolioId": "pf_default"}},
        },
    ],
    "claims": [{"text": "I created an alert", "occurrence": 0, "kind": "action"}],
    "memoryClaims": [],
    "asOf": {"oldest": T0 - 7_200_000, "newest": T0 - 3_600_000},
    "stale": None,
    "notChecked": [{"what": "get_news", "reason": "timed_out"}],
    "mostlyUnverified": False,
}

CONFIRM_INTERRUPT: dict[str, Any] = {
    "id": "int_aa01",
    "reason": "confirm",
    "toolCallId": "call_2",
    "expiresAt": T0 + 600_000,
    "payload": {
        "kind": "price_alert",
        "tool": "create_price_alert",
        "label": "Price alert",
        "verb": "Create alert",
        "lines": [
            {"label": "Instrument", "value": "AAPL.US", "mono": True},
            {"label": "When", "value": "above 200.00 USD"},
            {"label": "Channels", "value": "Push, Telegram"},
        ],
    },
}

QUESTION_INTERRUPT: dict[str, Any] = {
    "id": "int_bb02",
    "reason": "question",
    "toolCallId": "call_4",
    "expiresAt": T0 + 600_000,
    "payload": {
        "prompt": "Which listing do you mean?",
        "kind": "choices",
        "choices": [
            {"id": "SAP.XETRA", "label": "SAP SE", "detail": "XETRA, EUR"},
            {"id": "SAP.US", "label": "SAP SE ADR", "detail": "NYSE, USD"},
        ],
    },
}

#: One case per chat event kind (and so per AG-UI type and custom name).
SINGLE: dict[str, list[dict[str, Any]]] = {
    "run_started": [ev("run_started", {"userMessageId": 11, "kind": "message"})],
    "run_started_resume": [
        ev("run_started", {"userMessageId": 11, "kind": "resume", "parentRunId": "trn_prev"})
    ],
    "status_queued": [ev("status", {"phase": "queued", "startedAt": T0, "ahead": 2})],
    "status_tool": [
        ev(
            "status",
            {
                "phase": "tool",
                "startedAt": T0,
                "step": 2,
                "maxSteps": 8,
                "toolLabel": "Read portfolio",
            },
        )
    ],
    "status_idle_wait": [ev("status", {"phase": "idle_wait", "startedAt": T0, "sinceMs": 12000})],
    "step_started": [ev("step_started", {"stepName": "skill:portfolio-review:1"})],
    "step_finished": [ev("step_finished", {"stepName": "skill:portfolio-review:1"})],
    "reasoning": [
        ev("reasoning_start", {"messageId": 12}),
        ev("reasoning_delta", {"messageId": 12, "delta": "Check the positions first."}),
        ev("reasoning_end", {"messageId": 12}),
    ],
    "text": [
        ev("text_start", {"messageId": 12}),
        ev("text_delta", {"messageId": 12, "delta": "Your **paper** book"}),
        ev("text_end", {"messageId": 12}),
    ],
    "tool_call": [
        ev(
            "tool_call",
            {
                "toolCallId": "call_1",
                "toolCallName": "get_portfolio",
                "parentMessageId": 12,
                "arguments": {"portfolio_id": "pf_default"},
            },
        )
    ],
    "tool_meta": [
        ev(
            "tool_meta",
            {
                "toolCallId": "call_1",
                "tool": "get_portfolio",
                "label": "Read portfolio",
                "badge": "reads",
                "status": "done",
                "durationMs": 140,
                "trimmed": {"shownChars": 8000, "totalChars": 23000},
            },
        )
    ],
    "tool_meta_change": [
        ev(
            "tool_meta",
            {
                "toolCallId": "call_5",
                "tool": "create_watchlist",
                "label": "Create watchlist",
                "badge": "changes",
                "status": "done",
                "durationMs": 80,
                "change": {
                    "summary": "Created watchlist Tech",
                    "link": "/watchlists",
                    "undo": True,
                },
            },
        )
    ],
    "tool_result": [
        ev(
            "tool_result",
            {
                "messageId": 13,
                "toolCallId": "call_1",
                "content": '{"ok":true,"result":{"cash":1000}}',
            },
        )
    ],
    "widget": [
        ev(
            "widget",
            {
                "toolCallId": "call_1",
                "kind": "positions",
                "version": 1,
                "mode": "PAPER",
                "data": {
                    "rows": [{"ticker": "AAPL.US", "quantity": 10, "value": 1912.0}],
                    "currency": "EUR",
                },
                "totalRows": 1,
                "shownRows": 1,
                "openInStonks": {"path": "/portfolio", "query": {"id": "pf_default"}},
                "fallbackMarkdown": "| Ticker | Quantity | Value |\n|---|---|---|\n| AAPL.US | 10 | 1912.00 |",
            },
        )
    ],
    "suggested_order": [ev("suggested_order", SUGGESTED_ORDER)],
    "order_status": [
        ev(
            "order_status",
            {"draftId": "odr_5f2a", "status": "approved", "at": T0 + 60_000},
            run=None,
        )
    ],
    "grounding": [ev("grounding", GROUNDING)],
    "notice": [ev("notice", {"kind": "disclaimer", "messageId": 12, "data": {}})],
    "notice_standing_changes": [ev("notice", {"kind": "standing_changes", "data": {"count": 2}})],
    "outcome": [
        ev(
            "outcome",
            {
                "runId": RUN,
                "changes": [
                    {
                        "summary": "Created watchlist Tech",
                        "toolCallId": "call_5",
                        "link": "/watchlists",
                        "undo": True,
                    }
                ],
                "suggestedOrders": 1,
                "ordersPlaced": 0,
            },
        )
    ],
    "follow_ups": [
        ev(
            "follow_ups",
            {
                "messageId": 12,
                "items": [
                    {"kind": "check", "text": "Show the data behind this."},
                    {"kind": "topic", "text": "What drove the change in this portfolio?"},
                ],
            },
        )
    ],
    "queue": [
        ev(
            "queue",
            {
                "conversationId": THREAD,
                "items": [
                    {
                        "id": "aq_01",
                        "clientMessageId": "c0ffee00-0000-4000-8000-000000000001",
                        "text": "and the risk?",
                        "attachmentIds": [],
                        "contextRefs": [],
                        "state": "queued",
                        "createdAt": T0,
                    },
                    {
                        "id": "aq_02",
                        "clientMessageId": "c0ffee00-0000-4000-8000-000000000002",
                        "text": "other chat waits",
                        "attachmentIds": [],
                        "contextRefs": [],
                        "state": "waiting_other_chat",
                        "otherConversation": {"id": "cnv_other", "title": "Lab runs"},
                        "createdAt": T0 + 1,
                    },
                ],
                "hold": None,
            },
            run=None,
        )
    ],
    "conversation": [
        ev(
            "conversation",
            {"title": "Paper book review", "thinking": True, "activeLeafId": 14},
            run=None,
        )
    ],
    "user_message": [
        ev(
            "user_message",
            {
                "messageId": 11,
                "clientMessageId": "c0ffee00-0000-4000-8000-000000000000",
                "parentId": 10,
                "text": "How is my paper book doing?",
                "attachmentIds": [],
                "createdAt": T0,
            },
            run=None,
        )
    ],
    "reset": [ev("reset", {"reason": "buffer_expired"}, run=None)],
    "interrupt_confirm": [
        ev(
            "interrupt",
            {
                "interrupts": [CONFIRM_INTERRUPT],
                "ending": "awaiting_confirm",
                "assistantMessageId": 12,
            },
        )
    ],
    "interrupt_question": [
        ev(
            "interrupt",
            {
                "interrupts": [QUESTION_INTERRUPT],
                "ending": "awaiting_input",
                "assistantMessageId": 12,
            },
        )
    ],
    "done": [ev("done", {"ending": "answered", "assistantMessageId": 12})],
    "done_length": [ev("done", {"ending": "length", "assistantMessageId": 12})],
    "error": [
        ev(
            "error",
            {
                "message": "The model server is not running.",
                "code": "model_offline",
                "partialKept": False,
            },
        )
    ],
    "error_rate_limited": [
        ev(
            "error",
            {
                "message": "Too many messages this minute.",
                "code": "rate_limited",
                "retryAfterMs": 20000,
                "partialKept": False,
            },
        )
    ],
    # ---- the live layer (docs/design/assistant-chat.md, Live events) ----
    "tool_call_start": [
        ev(
            "tool_call_start",
            {"toolCallId": "call_1", "toolCallName": "get_bars", "parentMessageId": 12},
        )
    ],
    "reasoning_segment": [
        ev("reasoning_start", {"messageId": 12, "segment": 1}),
        ev("reasoning_delta", {"messageId": 12, "delta": "They rose."}),
        ev("reasoning_end", {"messageId": 12, "segment": 1, "durationMs": 840}),
    ],
    "usage": [
        ev(
            "usage",
            {
                "runId": RUN,
                "completionTokens": 42,
                "tokensPerSecond": 21.0,
                "elapsedMs": 2000,
                "estimated": True,
                "contextPct": 12.5,
            },
        )
    ],
    "tool_progress": [
        ev(
            "tool_progress",
            {"toolCallId": "call_1", "pct": 50, "message": "Trial 2 of 4", "jobId": "job_1"},
        )
    ],
    "plan": [
        ev(
            "plan",
            {
                "runId": RUN,
                "items": [
                    {"id": "1", "text": "Read the portfolio", "status": "done"},
                    {"id": "2", "text": "Check the cash", "status": "active"},
                    {"id": "3", "text": "Write the summary", "status": "pending"},
                ],
            },
        )
    ],
    "paused": [
        ev(
            "paused",
            {
                "runId": RUN,
                "resumeAfter": "update",
                "text": "Paused for an update, continues by itself",
            },
        ),
        ev("done", {"ending": "paused_update", "assistantMessageId": 12}),
    ],
    "stop_ack": [ev("stop_ack", {"runId": RUN, "writeRunning": True})],
    "done_usage": [
        ev(
            "done",
            {
                "ending": "answered",
                "assistantMessageId": 12,
                "usage": {
                    "promptTokens": 260,
                    "completionTokens": 21,
                    "tokensPerSecond": 30.0,
                    "loadMs": 0,
                    "elapsedMs": 1400,
                    "modelCalls": 2,
                    "toolMs": 120,
                },
            },
        )
    ],
}

_MSG = {"messageId": 12}

#: Whole runs, in the order the runner emits them.
SEQUENCES: dict[str, list[dict[str, Any]]] = {
    "sequence_plain_turn": [
        ev("user_message", {**SINGLE["user_message"][0]["data"]}, run=None),
        ev("run_started", {"userMessageId": 11, "kind": "message"}),
        ev("status", {"phase": "thinking", "startedAt": T0}),
        ev("status", {"phase": "writing", "startedAt": T0 + 400}),
        ev("text_start", _MSG),
        ev("text_delta", {**_MSG, "delta": "Hello. "}),
        ev("text_delta", {**_MSG, "delta": "Your book holds **one** position."}),
        ev("text_end", _MSG),
        ev("status", {"phase": "checking_figures", "startedAt": T0 + 900}),
        ev(
            "grounding",
            {**GROUNDING, "figures": [], "claims": [], "notChecked": [], "asOf": None},
        ),
        ev("outcome", {"runId": RUN, "changes": [], "suggestedOrders": 0, "ordersPlaced": 0}),
        ev("done", {"ending": "answered", "assistantMessageId": 12}),
    ],
    "sequence_tool_read": [
        ev("run_started", {"userMessageId": 11, "kind": "message"}),
        ev("status", {"phase": "thinking", "startedAt": T0}),
        ev(
            "tool_call",
            {
                "toolCallId": "call_1",
                "toolCallName": "get_portfolio",
                "parentMessageId": 12,
                "arguments": {},
            },
        ),
        ev(
            "tool_meta",
            {
                "toolCallId": "call_1",
                "tool": "get_portfolio",
                "label": "Read portfolio",
                "badge": "reads",
                "status": "running",
            },
        ),
        ev(
            "status",
            {
                "phase": "tool",
                "startedAt": T0 + 300,
                "step": 1,
                "maxSteps": 8,
                "toolLabel": "Read portfolio",
            },
        ),
        ev(
            "tool_result",
            {
                "messageId": 13,
                "toolCallId": "call_1",
                "content": '{"ok":true,"result":{"cash":1000}}',
            },
        ),
        ev(
            "tool_meta",
            {
                "toolCallId": "call_1",
                "tool": "get_portfolio",
                "label": "Read portfolio",
                "badge": "reads",
                "status": "done",
                "durationMs": 120,
            },
        ),
        ev("text_start", {"messageId": 14}),
        ev("text_delta", {"messageId": 14, "delta": "You hold 1000 in cash."}),
        ev("text_end", {"messageId": 14}),
        ev(
            "grounding",
            {
                **GROUNDING,
                "messageId": 14,
                "figures": [
                    {
                        "text": "1000",
                        "occurrence": 0,
                        "status": "verified",
                        "source": {
                            "toolCallId": "call_1",
                            "tool": "get_portfolio",
                            "key": "cash",
                            "asOf": None,
                        },
                    }
                ],
                "claims": [],
                "notChecked": [],
            },
        ),
        ev("outcome", {"runId": RUN, "changes": [], "suggestedOrders": 0, "ordersPlaced": 0}),
        ev("done", {"ending": "answered", "assistantMessageId": 14}),
    ],
    "sequence_confirm": [
        ev("run_started", {"userMessageId": 11, "kind": "message"}),
        ev(
            "tool_call",
            {
                "toolCallId": "call_2",
                "toolCallName": "create_price_alert",
                "parentMessageId": 12,
                "arguments": {"ticker": "AAPL.US", "above": 200},
            },
        ),
        ev(
            "tool_meta",
            {
                "toolCallId": "call_2",
                "tool": "create_price_alert",
                "label": "Create price alert",
                "badge": "changes",
                "status": "waiting",
            },
        ),
        ev(
            "interrupt",
            {
                "interrupts": [CONFIRM_INTERRUPT],
                "ending": "awaiting_confirm",
                "assistantMessageId": 12,
            },
        ),
        ev(
            "queue",
            {"conversationId": THREAD, "items": [], "hold": "card"},
            run=None,
        ),
    ],
    "sequence_stopped": [
        ev("run_started", {"userMessageId": 11, "kind": "message"}),
        ev("text_start", _MSG),
        ev("text_delta", {**_MSG, "delta": "Partial ans"}),
        ev("text_end", _MSG),
        ev("outcome", {"runId": RUN, "changes": [], "suggestedOrders": 0, "ordersPlaced": 0}),
        ev("done", {"ending": "stopped", "assistantMessageId": 12}),
        ev("queue", {"conversationId": THREAD, "items": [], "hold": "stopped"}, run=None),
    ],
    "sequence_suggest_order": [
        ev("run_started", {"userMessageId": 11, "kind": "message"}),
        ev(
            "tool_call",
            {
                "toolCallId": "call_3",
                "toolCallName": "draft_order",
                "parentMessageId": 12,
                "arguments": {"ticker": "AAPL.US", "side": "buy", "quantity": 10, "limit": 190.5},
            },
        ),
        ev(
            "tool_result",
            {
                "messageId": 13,
                "toolCallId": "call_3",
                "content": '{"ok":true,"result":{"id":"odr_5f2a"}}',
            },
        ),
        ev("suggested_order", SUGGESTED_ORDER),
        ev(
            "tool_meta",
            {
                "toolCallId": "call_3",
                "tool": "draft_order",
                "label": "Suggest order",
                "badge": "changes",
                "status": "done",
            },
        ),
        ev("text_start", {"messageId": 14}),
        ev("text_delta", {"messageId": 14, "delta": "I drafted the order for your review."}),
        ev("text_end", {"messageId": 14}),
        ev("notice", {"kind": "disclaimer", "messageId": 14, "data": {}}),
        ev("outcome", {"runId": RUN, "changes": [], "suggestedOrders": 1, "ordersPlaced": 0}),
        ev("done", {"ending": "answered", "assistantMessageId": 14}),
    ],
}


def all_cases() -> dict[str, list[dict[str, Any]]]:
    return {**SINGLE, **SEQUENCES}
