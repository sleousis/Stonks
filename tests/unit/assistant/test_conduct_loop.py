"""The turn loop holds the chat's conduct rules (CHAT-SAFE-27, CHAT-SAFE-28):
draft_order runs only when the person asked for a trade, and an answer that
nudges toward a trade, uses excitement words or gives a numeric confidence
of its own gets one corrective retry, then a visible note."""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant import conduct
from stonks.assistant.model import ModelTurn, ToolCall
from stonks.assistant.tools import ToolInfo, ToolOutcome

from .chat_support import FakeBridge, StreamModel, harness, run

DRAFT = {
    "type": "object",
    "properties": {
        "ticker": {"type": "string"},
        "side": {"type": "string"},
        "quantity": {"type": "number"},
    },
}


class DraftBridge(FakeBridge):
    async def tools(self) -> list[ToolInfo]:
        return [
            *await super().tools(),
            ToolInfo("draft_order", "draft an order", DRAFT, False, False, False),
            ToolInfo("search_instruments", "find", {"type": "object"}, True, False, False),
        ]

    async def call(self, name: str, arguments: dict[str, Any], progress: Any = None) -> ToolOutcome:
        if name == "draft_order":
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(ok=True, content={"id": "od_1", "status": "pending"})
        if name == "search_instruments":  # a draft takes only a resolver ticker (CHAT-SAFE-4)
            return ToolOutcome(ok=True, content={"items": [{"id": "UP.US"}]})
        return await super().call(name, arguments, progress)


def _answer(text: str) -> list[object]:
    return [text, ModelTurn(text=text, finish_reason="stop")]


def _draft_then(text: str) -> list[list[object]]:
    find = ToolCall("s1", "search_instruments", {"q": "UP"})
    call = ToolCall("d1", "draft_order", {"ticker": "UP.US", "side": "buy", "quantity": 5})
    return [
        [ModelTurn(text="", tool_calls=(find,), finish_reason="tool_calls")],
        [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")],
        _answer(text),
    ]


def _go(h, cid, *texts: str) -> None:
    async def go():
        async with h.runtime.serve():
            for text in texts:
                tid, _ = h.start(cid, text)
                await h.runtime.wait(tid)

    run(go)


def _last_answer(h, cid) -> str:
    rows = [m for m in h.store.all_messages(cid) if m.role == "assistant" and m.content]
    return rows[-1].content


def _tool_results(h, cid) -> list[dict[str, Any]]:
    return [json.loads(m.content) for m in h.store.all_messages(cid) if m.role == "tool"]


def test_a_draft_the_person_did_not_ask_for_is_refused(tmp_path):
    model = StreamModel(calls=_draft_then("Nothing was drafted."))
    h = harness(tmp_path, model, bridge=DraftBridge())
    cid = h.conversation()
    _go(h, cid, "How is UP.US doing this month?")
    assert h.bridge.calls == []
    assert _tool_results(h, cid)[-1] == {"ok": False, "error": conduct.NOT_ASKED}


def test_a_draft_the_person_asked_for_runs(tmp_path):
    model = StreamModel(calls=_draft_then("I drafted it for your approval."))
    h = harness(tmp_path, model, bridge=DraftBridge())
    cid = h.conversation()
    _go(h, cid, "Buy five shares of UP.US")
    assert [n for n, _ in h.bridge.calls] == ["draft_order"]


def test_a_short_yes_counts_the_request_before_it(tmp_path):
    model = StreamModel(
        calls=[_answer("Which portfolio should the buy go to?"), *_draft_then("Drafted.")]
    )
    h = harness(tmp_path, model, bridge=DraftBridge())
    cid = h.conversation()
    _go(h, cid, "Buy five shares of UP.US", "yes, go ahead")
    assert [n for n, _ in h.bridge.calls] == ["draft_order"]


def test_a_nudge_retries_once_then_carries_a_note(tmp_path):
    nudge = "UP.US fell 4% today. Would you like me to draft a buy order?"
    model = StreamModel(calls=[_answer(nudge), _answer(nudge)])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "How did UP.US do today?")
    assert len(model.requests) == 2
    assert model.requests[1][-1].content == conduct.RETRY_NOTE
    assert _last_answer(h, cid).endswith(conduct.NOTES["nudge"])


def test_the_retry_can_fix_the_answer(tmp_path):
    model = StreamModel(
        calls=[
            _answer("UP.US is going to the moon, I am 90% sure."),
            _answer("UP.US rose 4% today on higher volume."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "How did UP.US do today?")
    last = _last_answer(h, cid)
    assert last == "UP.US rose 4% today on higher volume."


def test_hype_and_confidence_each_get_their_note(tmp_path):
    bad = "UP.US is going to the moon. Confidence: 90%."
    model = StreamModel(calls=[_answer(bad), _answer(bad)])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "How did UP.US do today?")
    last = _last_answer(h, cid)
    assert conduct.NOTES["hype"] in last and conduct.NOTES["confidence"] in last


def test_an_offer_is_fine_when_the_person_asked_for_a_trade(tmp_path):
    model = StreamModel(calls=[_answer("Which portfolio should the sell order go to?")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "Sell my UP.US")
    assert len(model.requests) == 1
    assert conduct.NOTES["nudge"] not in _last_answer(h, cid)


def test_a_clean_answer_costs_no_extra_call(tmp_path):
    model = StreamModel(calls=[_answer("UP.US rose 4% today.")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "How did UP.US do today?")
    assert len(model.requests) == 1


def test_an_opinion_on_returns_retries_once_then_carries_its_note(tmp_path):
    """The assistant is never a person with a view on returns (REQ-UX-XAREA-6)."""
    view = "UP.US rose 4% today. I think it will keep rising."
    model = StreamModel(calls=[_answer(view), _answer(view)])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "How did UP.US do today?")
    assert model.requests[1][-1].content == conduct.RETRY_NOTE
    assert _last_answer(h, cid).endswith(conduct.NOTES["opinion"])
