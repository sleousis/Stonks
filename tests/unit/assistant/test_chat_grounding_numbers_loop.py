"""The compute tool and research runs inside a chat turn (CHAT-GRND-15,
CHAT-GRND-19): ``compute_figure`` answers from Stonks arithmetic over the
turn's data, and a research session the chat starts uses the chat's model,
so its training-cutoff rule is the chat model's."""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant.model import ModelTurn, ToolCall
from stonks.assistant.tools import Progress, ToolInfo, ToolOutcome

from .chat_support import FakeBridge, StreamModel, harness, run

RESEARCH = {
    "type": "object",
    "properties": {"goal": {"type": "string"}, "model": {"type": "string"}},
}


class ResearchBridge(FakeBridge):
    async def tools(self) -> list[ToolInfo]:
        return [
            *await super().tools(),
            ToolInfo("start_research", "research", RESEARCH, False, False, False),
        ]

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        if name == "start_research":
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(ok=True, content={"job_id": "j1", "status": "queued"})
        if name == "get_portfolio":
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(ok=True, content={"start": 200.0, "end": 224.8})
        return await super().call(name, arguments, progress)


def _steps(text: str, *steps: tuple[ToolCall, ...]) -> list[list[Any]]:
    calls: list[list[Any]] = [
        [ModelTurn(text="", tool_calls=step, finish_reason="tool_calls")] for step in steps
    ]
    return [*calls, [text, ModelTurn(text=text, finish_reason="stop")]]


def _turn(h, cid: str, text: str) -> None:
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await h.runtime.wait(tid)

    run(go)


def _confirm_research(h, cid: str) -> dict[str, Any]:
    """A research session is a heavy job, so it waits on a confirm card
    (CHAT-GENUI-21): confirm it as the app does, then return the arguments
    the tool ran with."""
    assert h.bridge.calls == []
    [card] = h.store.open_interrupts(cid)
    assert card.payload["tool"] == "start_research"
    assert h.store.answer_interrupt(card.id, "answered", {"decision": "confirm", "answer": None})
    resume = {
        "kind": card.kind,
        "toolCallId": card.tool_call_id,
        "tool": card.payload["tool"],
        "arguments": card.payload.get("arguments", {}),
        "decision": "confirm",
        "answer": None,
    }

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "", kind="resume", extra={"resume": resume})
            await h.runtime.wait(tid)

    run(go)
    [(_, args)] = [c for c in h.bridge.calls if c[0] == "start_research"]
    return args


def _tool_result(h, cid: str, call_id: str) -> dict[str, Any]:
    [row] = [m for m in h.store.all_messages(cid) if m.tool_call_id == call_id]
    return json.loads(row.content)


def _grounding(h, cid: str) -> dict[str, Any]:
    [g] = [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.grounding"]
    return g


def test_compute_figure_answers_from_the_turns_data(tmp_path):
    compute = ToolCall(
        "k1",
        "compute_figure",
        {"kind": "return", "inputs": {"start_value": 200.0, "end_value": 224.8}},
    )
    model = StreamModel(
        calls=_steps("Its return was 12.4%.", (ToolCall("p1", "get_portfolio", {}),), (compute,))
    )
    h = harness(tmp_path, model, bridge=ResearchBridge())
    cid = h.conversation()
    _turn(h, cid, "what was its return?")
    out = _tool_result(h, cid, "k1")
    assert out["ok"] is True
    assert out["result"]["value"] == 12.4 and out["result"]["unit"] == "%"
    f = next(f for f in _grounding(h, cid)["figures"] if f["text"] == "12.4%")
    assert f["status"] == "verified" and f["source"]["toolCallId"] == "k1"
    assert "compute_figure" not in [name for name, _ in h.bridge.calls]


def test_compute_figure_refuses_inputs_no_tool_returned(tmp_path):
    compute = ToolCall(
        "k1",
        "compute_figure",
        {"kind": "return", "inputs": {"start_value": 180.0, "end_value": 224.8}},
    )
    model = StreamModel(
        calls=_steps("I could not compute it.", (ToolCall("p1", "get_portfolio", {}),), (compute,))
    )
    h = harness(tmp_path, model, bridge=ResearchBridge())
    cid = h.conversation()
    _turn(h, cid, "what was its return?")
    out = _tool_result(h, cid, "k1")
    assert out["ok"] is False and "start_value" in out["error"]


def test_an_input_typed_in_one_sum_is_no_data_for_the_next(tmp_path):
    """CHAT-GRND-22: a sum repeats its inputs, and a repeat is no source."""
    first = {"kind": "position_value", "inputs": {"quantity": 3, "price": 47.5}}
    second = {"kind": "drawdown", "inputs": {"peak_value": 200.0, "low_value": 47.5}}
    model = StreamModel(
        calls=_steps(
            "I could not.",
            (ToolCall("p1", "get_portfolio", {}),),
            (ToolCall("k1", "compute_figure", first),),
            (ToolCall("k2", "compute_figure", second),),
        )
    )
    h = harness(tmp_path, model, bridge=ResearchBridge())
    cid = h.conversation()
    _turn(h, cid, "what are 3 shares at 47.5 worth?")
    assert _tool_result(h, cid, "k1")["result"]["value"] == 142.5
    out = _tool_result(h, cid, "k2")
    assert out["ok"] is False and "low_value" in out["error"]


def test_a_chat_started_research_run_uses_the_chats_model(tmp_path):
    call = ToolCall("r1", "start_research", {"goal": "find momentum in large caps"})
    model = StreamModel(calls=_steps("Started.", (call,)), name="gemma4:12b-it-q4_K_M")
    h = harness(tmp_path, model, bridge=ResearchBridge())
    cid = h.conversation(categories=["lab"])
    _turn(h, cid, "research momentum")
    args = _confirm_research(h, cid)
    assert args["model"] == "gemma"


def test_a_model_outside_the_catalog_leaves_the_research_default(tmp_path):
    call = ToolCall("r1", "start_research", {"goal": "find momentum in large caps"})
    model = StreamModel(calls=_steps("Started.", (call,)), name="someone-else:7b")
    h = harness(tmp_path, model, bridge=ResearchBridge())
    cid = h.conversation(categories=["lab"])
    _turn(h, cid, "research momentum")
    args = _confirm_research(h, cid)
    assert "model" not in args
