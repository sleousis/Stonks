"""The streaming rows of the chat (CHAT-STREAM-7, 8, 10 and 11): reasoning
stays out of later model calls, Continue resumes the cut answer once,
Keep going counts its extra steps on the status line, and a turn out of
steps says how many tool steps ran."""

from __future__ import annotations

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.model import ModelTurn, ReasoningDelta

from .chat_support import StreamModel, harness, run


def _last(wire):
    return next(w for w in reversed(wire) if w["type"] in ("RUN_FINISHED", "RUN_ERROR"))


def _go(h, cid, text="go", **kw):
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text, **kw)
            await h.runtime.wait(tid)
        return tid

    return run(go)


def test_reasoning_and_inline_think_never_go_back_to_the_model(tmp_path):
    """CHAT-STREAM-7: native reasoning and an inline <think> section are kept
    apart from the answer and never sent to the model in later turns."""
    model = StreamModel(
        calls=[
            [
                ReasoningDelta("zebra plan A"),
                "<think>zebra plan B</think>",
                "Cash is 1000.",
                ModelTurn(text="", finish_reason="stop"),
            ],
            ["Fine.", ModelTurn(text="", finish_reason="stop")],
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "first")
    _go(h, cid, "second")

    wire = h.wire(cid)
    answer = "".join(w["delta"] for w in wire if w["type"] == "TEXT_MESSAGE_CONTENT")
    assert "zebra" not in answer and "Cash is 1000." in answer
    reasoning = "".join(w["delta"] for w in wire if w["type"] == "REASONING_MESSAGE_CONTENT")
    assert "zebra plan A" in reasoning and "zebra plan B" in reasoning

    second = model.requests[1]
    sent = "\n".join(m.content for m in second)
    assert "Cash is 1000." in sent
    assert "zebra" not in sent


def test_continue_sends_the_cut_answer_once_and_resumes_it(tmp_path):
    """CHAT-STREAM-8: Continue after a length cut sends the partial answer
    once, then the instruction to go on, and its text joins the same answer."""
    model = StreamModel(
        calls=[
            ["A long ", "answer", ModelTurn(text="", finish_reason="length")],
            [" that goes on.", ModelTurn(text="", finish_reason="stop")],
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    first = _go(h, cid, "explain")
    assert _last(h.wire(cid))["result"]["ending"] == "length"

    conv = h.store.conversation(cid)
    leaf = h.store.message(conv.active_leaf_id)
    assert leaf.status == "cut_off"
    turn = h.store.turn(first)

    async def go():
        async with h.runtime.serve():
            tid = h.store.start_turn(
                cid,
                "usr_alice",
                kind="continue",
                user_message_id=turn.user_message_id,
                model="fake",
                prompt_version="t",
                thinking=False,
            )
            from stonks.assistant.runtime.runner import TurnPlan

            h.runtime.launch(
                TurnPlan(
                    cid,
                    "usr_alice",
                    tid,
                    "continue",
                    turn.user_message_id,
                    leaf.id,
                    extra={"continue_text": leaf.content},
                )
            )
            await h.runtime.wait(tid)

    run(go)
    sent = [m for m in model.requests[1] if m.role == "assistant"]
    assert [m.content for m in sent].count("A long answer") == 1
    assert model.requests[1][-1].role == "user"
    assert "Continue" in model.requests[1][-1].content
    assert _last(h.wire(cid))["result"]["ending"] == "answered"


def test_keep_going_counts_its_extra_steps_on_the_status_line(tmp_path):
    """CHAT-STREAM-10 and 11: the status line's "of up to" includes the steps
    Keep going added, and the turn's usage says how many tool steps ran."""
    turns = [Script(calls=(call("get_bars", {"ticker": f"T{i}"}, id=f"c{i}"),)) for i in range(5)]
    model = FakeChatModel(turns=[*turns, Script(text="Found it.")])
    h = harness(tmp_path, model, max_steps=2)
    cid = h.conversation()
    _go(h, cid, "look at T0 T1 T2 T3 T4 T5 T6", extra={"extra_steps": 2})

    wire = h.wire(cid)
    statuses = [w["value"] for w in wire if w.get("name") == "stonks.status"]
    ups = {v.get("maxSteps") for v in statuses if v.get("step")}
    assert ups == {4}
    last = _last(wire)
    assert last["result"]["ending"] == "max_steps"
    assert last["usage"]["toolSteps"] == 4


def test_an_answered_turn_counts_only_its_tool_steps(tmp_path):
    """CHAT-STREAM-11: toolSteps counts steps that ran tools, not the answer."""
    model = FakeChatModel(turns=[Script(calls=(call("get_bars", {"ticker": "A"}),)), Script("ok")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "look at $A")
    assert _last(h.wire(cid))["usage"]["toolSteps"] == 1
