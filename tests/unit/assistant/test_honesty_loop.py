"""The turn loop's claim check (2026-12-12, cnv_a556): an answer that says
an action started with no successful tool behind it gets one corrective
retry, then a visible note. Clean answers cost nothing extra."""

from __future__ import annotations

import json

from stonks.assistant.honesty import ACTION_NOTE, PROMISE_NOTE, RETRY_NOTE
from stonks.assistant.model import ModelTurn, ToolCall
from stonks.assistant.tools import ToolInfo, ToolOutcome

from .chat_support import OBJ, FakeBridge, StreamModel, harness, run


def _answer(text: str) -> list[object]:
    return [text, ModelTurn(text=text, finish_reason="stop")]


def _run_once(h, cid, text="go"):
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await h.runtime.wait(tid)
        return tid

    return run(go)


def _last_answer(h, cid) -> str:
    rows = [m for m in h.store.all_messages(cid) if m.role == "assistant" and m.content]
    return rows[-1].content


def test_an_unbacked_claim_retries_once_then_carries_a_note(tmp_path):
    model = StreamModel(
        calls=[
            _answer("I am now starting a research session on the draft."),
            _answer("The research session is now running."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _run_once(h, cid)
    assert len(model.requests) == 2
    assert model.requests[1][-1].content == RETRY_NOTE
    assert _last_answer(h, cid).endswith(ACTION_NOTE)
    assert h.bridge.calls == []


def test_a_promise_to_notify_later_gets_its_own_note(tmp_path):
    model = StreamModel(
        calls=[
            _answer("I will notify you once the backtest is complete."),
            _answer("I will notify you once the backtest is complete."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _run_once(h, cid)
    assert _last_answer(h, cid).endswith(PROMISE_NOTE)


def test_the_retry_can_make_the_claim_true(tmp_path):
    alert = ToolCall("a1", "create_price_alert", {"ticker": "AAPL.US", "above": 200})
    model = StreamModel(
        calls=[
            _answer("I have created the price alert."),
            [ModelTurn(text="", tool_calls=(alert,), finish_reason="tool_calls")],
            _answer("I have created the price alert for AAPL.US above 200."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["alerts"])
    # the person said "don't ask again": an alert otherwise waits (CHAT-GENUI-15)
    h.store.allow_tool(cid, "create_price_alert")
    _run_once(h, cid, "look at AAPL.US")
    assert [n for n, _ in h.bridge.calls] == ["create_price_alert"]
    assert len(model.requests) == 3
    assert ACTION_NOTE not in _last_answer(h, cid)


def test_a_clean_answer_is_one_call(tmp_path):
    model = StreamModel(calls=[_answer("Your portfolio holds 10 AAPL.US.")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _run_once(h, cid)
    assert len(model.requests) == 1
    assert _last_answer(h, cid) == "Your portfolio holds 10 AAPL.US."


def test_a_backed_claim_is_left_alone(tmp_path):
    bars = ToolCall("b1", "get_bars", {"ticker": "AAPL.US"})
    alert = ToolCall("a1", "create_price_alert", {"ticker": "AAPL.US", "above": 200})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(bars, alert), finish_reason="tool_calls")],
            _answer("I have created the price alert. You will be notified when it fires."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["alerts"])
    # the person said "don't ask again": an alert otherwise waits (CHAT-GENUI-15)
    h.store.allow_tool(cid, "create_price_alert")
    _run_once(h, cid, "look at AAPL.US")
    assert len(model.requests) == 2
    assert _last_answer(h, cid).endswith("when it fires.")


class _SwingBridge(FakeBridge):
    async def tools(self) -> list[ToolInfo]:
        return [
            *await super().tools(),
            ToolInfo("get_strategy", "one strategy", OBJ, True, False, False),
        ]

    async def call(self, name, arguments, progress=None):
        if name == "get_strategy":
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(
                ok=True,
                content={"id": "swing", "class_path": "pkg.swing:Swing", "status": "retired"},
            )
        return await super().call(name, arguments, progress)


def test_the_model_reads_the_class_strategy_hint(tmp_path):
    get = ToolCall("g1", "get_strategy", {"strategy_id": "swing"})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(get,), finish_reason="tool_calls")],
            _answer("It is a Python class strategy."),
        ]
    )
    h = harness(tmp_path, model, bridge=_SwingBridge())
    cid = h.conversation()
    _run_once(h, cid)
    tool_row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    payload = json.loads(tool_row.content)
    assert "run_lab" in payload["hint"] and "pkg.swing:Swing" in payload["hint"]


def test_a_tool_in_an_enabled_category_the_bridge_lacks_says_why(tmp_path):
    """cnv_a556: lab was on, yet start_research was refused as "not available".
    The refusal now names the reason the model and the person can act on."""
    start = ToolCall("s1", "start_research", {"goal": "Find momentum setups."})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(start,), finish_reason="tool_calls")],
            _answer("Research sessions are not available to your account."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["lab"])
    _run_once(h, cid)
    tool_row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    error = json.loads(tool_row.content)["error"]
    assert error.startswith("Not run: ") and "not available to your account" in error


def test_a_tool_whose_category_is_off_names_the_category(tmp_path):
    start = ToolCall("s1", "start_research", {"goal": "Find momentum setups."})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(start,), finish_reason="tool_calls")],
            _answer("Turn the lab category on first."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["studio"])
    _run_once(h, cid)
    tool_row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    assert "enable_tool_category('lab')" in json.loads(tool_row.content)["error"]
