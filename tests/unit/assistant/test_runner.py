"""The turn runner (design D2, D3, D5; CHAT-FAIL-4..8, CHAT-TOOL-11..12, CHAT-FAIL-15..17)."""

from __future__ import annotations

import json
import time

import anyio

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.model import ModelError, ModelTurn

from .chat_support import FakeBridge, StreamModel, harness, run, types, until


def _ending(wire):
    last = _last(wire)
    if last["type"] == "RUN_ERROR":
        return ("error", last["code"])
    return (last["outcome"], last["result"]["ending"])


def _last(wire):
    return next(w for w in reversed(wire) if w["type"] in ("RUN_FINISHED", "RUN_ERROR"))


def _text_so_far(h, cid):
    h.events.flush(cid)
    rows = h.events.replay(cid, 0) or []
    return "".join(w["delta"] for w in rows if w["type"] == "TEXT_MESSAGE_CONTENT")


def test_plain_answer_streams_and_is_stored(tmp_path):
    h = harness(tmp_path, FakeChatModel(turns=[Script(text="Your cash is 1000.")]))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    wire = h.wire(cid)
    names = types(wire)
    assert names[0] == "RUN_STARTED"
    assert "TEXT_MESSAGE_START" in names and "TEXT_MESSAGE_END" in names
    assert _ending(wire) == ("success", "answered")
    text = "".join(w["delta"] for w in wire if w["type"] == "TEXT_MESSAGE_CONTENT")
    assert text == "Your cash is 1000."
    conv = h.store.conversation(cid)
    leaf = h.store.message(conv.active_leaf_id)
    assert leaf.role == "assistant" and leaf.content == text and leaf.status == "complete"
    assert h.store.turn(tid).status == "done"
    assert [w["seq"] for w in wire] == list(range(1, len(wire) + 1))


def test_read_tool_runs_and_is_audited(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_portfolio", id="c1"),)), Script(text="Cash 1000.")]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    wire = h.wire(cid)
    names = types(wire)
    for kind in ("TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"):
        assert kind in names
    metas = [w["value"] for w in wire if w.get("name") == "stonks.tool_meta"]
    assert metas[-1]["status"] == "done" and metas[-1]["badge"] == "reads"
    assert h.bridge.calls == [("get_portfolio", {})]
    audit = h.store.audit_rows(turn_ids=[tid])
    assert [(a["tool"], a["status"], a["write"]) for a in audit] == [("get_portfolio", "done", 0)]
    tool_row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    assert json.loads(tool_row.content)["ok"] is True
    # the model saw the result marked untrusted
    second = model.requests[1][0]
    assert any('trust="untrusted"' in m.content for m in second if m.role == "tool")


def test_stop_cancels_within_a_second_and_keeps_the_partial(tmp_path):
    model = StreamModel(calls=[["Partial ", "answer", ("sleep", 30), " never"]])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            # both chunks are in before Stop
            await until(lambda: _text_so_far(h, cid) == "Partial answer")
            started = time.monotonic()
            assert await h.runtime.stop(tid)
            return tid, time.monotonic() - started

    tid, took = run(go)
    assert took < 1.0
    wire = h.wire(cid)
    assert _ending(wire) == ("success", "stopped")
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.content == "Partial answer" and leaf.status == "stopped"
    turn = h.store.turn(tid)
    assert turn.status == "stopped" and turn.outcome == "stopped"
    # the queue is held after a stop (nothing starts by itself)
    assert h.store.running_turn("usr_alice") is None


def test_stop_is_idempotent(tmp_path):
    h = harness(tmp_path, FakeChatModel(turns=[Script(text="done")]))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
            return await h.runtime.stop(tid), await h.runtime.stop(tid)

    assert run(go) == (False, False)


def test_a_write_waits_as_a_confirm_card_and_the_run_ends(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("engage_kill_switch", {"reason": "test"}, id="k1"),))]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["risk"])

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    wire = h.wire(cid)
    last = _last(wire)
    assert last["type"] == "RUN_FINISHED" and last["outcome"] == "interrupt"
    assert last["result"]["ending"] == "awaiting_confirm"
    (card,) = last["interrupts"]
    assert card["reason"] == "confirm" and card["toolCallId"] == "k1"
    assert card["payload"]["tool"] == "engage_kill_switch"
    assert h.bridge.calls == []  # nothing ran
    assert h.store.turn(tid).status == "paused"
    assert h.store.conversation(cid).queue_hold == "card"
    assert len(h.store.open_interrupts(cid)) == 1


def test_resume_confirm_runs_the_write_with_confirm(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("engage_kill_switch", {"reason": "test"}, id="k1"),)),
            Script(text="Trading is stopped."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["risk"])

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
            (card,) = h.store.open_interrupts(cid)
            assert h.store.answer_interrupt(card.id, "answered", {"decision": "confirm"})
            assert not h.store.answer_interrupt(
                card.id, "answered", {"decision": "confirm"}
            )  # first wins
            resume = {
                "kind": "confirm",
                "toolCallId": card.tool_call_id,
                "tool": card.payload["tool"],
                "arguments": card.payload["arguments"],
                "decision": "confirm",
            }
            conv = h.store.conversation(cid)
            t2 = h.store.start_turn(
                cid,
                "usr_alice",
                kind="resume",
                user_message_id=None,
                model="f",
                prompt_version="t",
                thinking=False,
                parent_turn_id=tid,
            )
            from stonks.assistant.runtime.runner import TurnPlan

            h.runtime.launch(
                TurnPlan(
                    cid,
                    "usr_alice",
                    t2,
                    "resume",
                    None,
                    conv.active_leaf_id,
                    parent_turn_id=tid,
                    extra={"resume": resume},
                )
            )
            await h.runtime.wait(t2)

    run(go)
    assert h.bridge.calls == [("engage_kill_switch", {"reason": "test", "confirm": True})]
    tools = [m for m in h.store.all_messages(cid) if m.role == "tool"]
    assert len(tools) == 1 and json.loads(tools[0].content)["ok"] is True
    assert _ending(h.wire(cid)) == ("success", "answered")


def test_a_research_write_runs_at_once(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("create_price_alert", {"ticker": "AAPL.US", "above": 200}),)),
            Script(text="Alert set."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["alerts"])
    # the person said "don't ask again": an alert otherwise waits (CHAT-GENUI-15)
    h.store.allow_tool(cid, "create_price_alert")

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at AAPL.US")
            await h.runtime.wait(tid)

    run(go)
    assert h.bridge.calls == [("create_price_alert", {"ticker": "AAPL.US", "above": 200})]
    metas = [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.tool_meta"]
    done = [m for m in metas if m["status"] == "done"][-1]
    assert done["badge"] == "changes"
    assert done["change"]["summary"] == "Created price alert for AAPL.US"


def test_ask_before_change_turns_a_research_write_into_a_card(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("create_price_alert", {"ticker": "AAPL.US"}),))]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["alerts"])
    h.store.update(cid, ask_before_change=1)

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at AAPL.US")
            await h.runtime.wait(tid)

    run(go)
    assert h.bridge.calls == []
    assert _last(h.wire(cid))["result"]["ending"] == "awaiting_confirm"


def test_unoffered_tool_and_bad_arguments_get_a_tool_error(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("engage_kill_switch", {"reason": "x"}, id="a"),)),
            Script(calls=(call("get_bars", {"ticker": 5}, id="b"),)),
            Script(text="Sorry."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()  # risk not enabled

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)

    run(go)
    assert h.bridge.calls == []
    tools = [json.loads(m.content) for m in h.store.all_messages(cid) if m.role == "tool"]
    # the refusal names the category that turns the tool on
    assert "risk category, which is off" in tools[0]["error"]
    assert "do not fit" in tools[1]["error"]
    assert _ending(h.wire(cid)) == ("success", "answered")


def test_the_same_call_three_times_ends_the_turn(tmp_path):
    same = Script(calls=(call("get_portfolio", {"ticker": "A"}),))
    model = FakeChatModel(turns=[same, same, same, Script(text="Summary so far.")])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at $A")
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    assert _ending(h.wire(cid)) == ("success", "loop_detected")
    assert len(h.bridge.calls) == 2
    assert h.store.turn(tid).outcome == "loop_detected"
    # the last model call had no tools (a summary)
    assert model.requests[-1][1] == []


def test_max_steps_ends_with_a_summary(tmp_path):
    turns = [Script(calls=(call("get_bars", {"ticker": f"T{i}"}),)) for i in range(3)]
    model = FakeChatModel(turns=[*turns, Script(text="Here is what I found.")])
    h = harness(tmp_path, model, max_steps=3)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at T0 T1 T2 T3 T4 T5 T6")
            await h.runtime.wait(tid)

    run(go)
    assert _ending(h.wire(cid)) == ("success", "max_steps")
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.content == "Here is what I found."


def test_a_model_error_ends_with_a_plain_code(tmp_path):
    model = FakeChatModel(turns=[Script(error="model server not reachable: ConnectError")])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    last = _last(h.wire(cid))
    assert last["type"] == "RUN_ERROR" and last["code"] == "model_offline"
    assert "ConnectError" not in last["message"]
    turn = h.store.turn(tid)
    assert turn.status == "failed" and turn.error_code == "model_offline"
    assert "ConnectError" in (turn.error_detail or "")


def test_first_byte_timeout(tmp_path):
    model = StreamModel(calls=[[("sleep", 5), "late"]])
    h = harness(tmp_path, model, first_byte_timeout_seconds=0.3)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            with anyio.fail_after(3):
                await h.runtime.wait(tid)

    run(go)
    assert _last(h.wire(cid))["code"] == "model_first_byte_timeout"


def test_idle_timeout_after_first_token(tmp_path):
    model = StreamModel(calls=[["Hello", ("sleep", 5), "late"]])
    h = harness(tmp_path, model, idle_timeout_seconds=0.3)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            with anyio.fail_after(3):
                await h.runtime.wait(tid)

    run(go)
    wire = h.wire(cid)
    assert _last(wire)["code"] == "model_idle_timeout"
    assert _last(wire)["partialKept"] is True


def test_a_repeating_answer_is_stopped(tmp_path):
    line = "The price went up and then it went up again today. "
    model = StreamModel(calls=[[line] * 40 + [ModelTurn(text="", finish_reason="stop")]])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)

    run(go)
    assert _ending(h.wire(cid)) == ("success", "repetition_stopped")
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.content.count("went up and then") <= 2


def test_cut_off_answer_ends_with_length(tmp_path):
    model = StreamModel(calls=[["A long ", "answer", ModelTurn(text="", finish_reason="length")]])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)

    run(go)
    assert _ending(h.wire(cid)) == ("success", "length")
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.status == "cut_off"


def test_reasoning_only_answer_is_empty_reasoning(tmp_path):
    from stonks.assistant.model import ReasoningDelta

    model = StreamModel(
        calls=[[ReasoningDelta("thinking hard"), ModelTurn(text="", finish_reason="length")]]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)

    run(go)
    wire = h.wire(cid)
    assert "REASONING_START" in types(wire)
    assert _ending(wire) == ("success", "empty_reasoning")


def test_stop_during_a_write_lets_the_write_finish(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("create_price_alert", {"ticker": "AAPL.US"}, id="w"),))]
    )
    bridge = FakeBridge(write_delay=0.6)
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation(categories=["alerts"])
    # the person said "don't ask again": an alert otherwise waits (CHAT-GENUI-15)
    h.store.allow_tool(cid, "create_price_alert")

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at AAPL.US")
            await until(lambda: bridge.calls)  # the write has started
            await h.runtime.stop(tid)
            return tid

    tid = run(go)
    assert bridge.finished == ["create_price_alert"]
    tool = [m for m in h.store.all_messages(cid) if m.role == "tool"]
    assert len(tool) == 1 and json.loads(tool[0].content)["ok"] is True
    assert h.store.turn(tid).outcome == "stopped"


def test_stop_during_a_read_answers_the_call_cancelled(tmp_path):
    model = FakeChatModel(turns=[Script(calls=(call("get_portfolio", id="r"),))])
    bridge = FakeBridge(delay=10)
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await until(lambda: bridge.calls)  # the read has started
            await h.runtime.stop(tid)

    run(go)
    (tool,) = [m for m in h.store.all_messages(cid) if m.role == "tool"]
    assert tool.tool_call_id == "r" and json.loads(tool.content) == {
        "ok": False,
        "error": "cancelled",
    }
    assert bridge.closed


def test_tool_timeout_is_a_tool_error(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_portfolio"),)), Script(text="It timed out.")]
    )
    h = harness(tmp_path, model, bridge=FakeBridge(delay=5), tool_timeout_seconds=0.3)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            with anyio.fail_after(4):
                await h.runtime.wait(tid)

    run(go)
    metas = [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.tool_meta"]
    assert metas[-1]["status"] == "timed_out"
    assert _ending(h.wire(cid)) == ("success", "answered")


def test_a_busy_store_is_retried_once(tmp_path):
    bridge = FakeBridge()
    bridge.fail_with["get_portfolio"] = "database is locked"
    model = FakeChatModel(turns=[Script(calls=(call("get_portfolio"),)), Script(text="Busy.")])
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)

    run(go)
    assert len(bridge.calls) == 2
    (tool,) = [m for m in h.store.all_messages(cid) if m.role == "tool"]
    assert "busy" in json.loads(tool.content)["error"]


def test_tool_markup_in_text_becomes_a_real_call(tmp_path):
    model = StreamModel(
        calls=[
            [
                '<tool_call>{"name": "get_portfolio", "arguments": {}}</tool_call>',
                ModelTurn(text="", finish_reason="stop"),
            ],
            ["Cash 1000.", ModelTurn(text="Cash 1000.", finish_reason="stop")],
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)

    run(go)
    assert h.bridge.calls == [("get_portfolio", {})]
    text = "".join(w["delta"] for w in h.wire(cid) if w["type"] == "TEXT_MESSAGE_CONTENT")
    assert "<tool_call>" not in text


def test_one_model_call_at_a_time_across_people(tmp_path):
    model = StreamModel(
        calls=[[("sleep", 0.4), "A", ModelTurn(text="A")], ["B", ModelTurn(text="B")]]
    )
    h = harness(tmp_path, model)
    a = h.conversation("usr_alice")
    b = h.conversation("usr_bob")

    async def go():
        async with h.runtime.serve():
            t1, _ = h.start(a, owner="usr_alice")
            await anyio.sleep(0.05)
            t2, _ = h.start(b, owner="usr_bob")
            await h.runtime.wait(t1)
            await h.runtime.wait(t2)

    run(go)
    statuses = [w["value"] for w in h.wire(b) if w.get("name") == "stonks.status"]
    assert statuses[0]["phase"] == "queued" and statuses[0]["ahead"] >= 1


def test_model_error_class_is_a_model_error():
    assert issubclass(ModelError, Exception)


def test_a_drain_lets_a_turn_finish_inside_its_grace(tmp_path):
    h = harness(tmp_path, FakeChatModel(turns=[Script(text="Cash 1000.", delay=0.1)]))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            h.runtime.begin_drain(60)
            assert h.runtime.live() == [cid]
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    assert h.store.turn(tid).outcome == "answered"
    assert "stonks.paused" not in types(h.wire(cid))


def test_after_the_grace_a_turn_pauses_before_its_next_model_call(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_portfolio", id="c1"),)), Script(text="Cash 1000.")]
    )
    h = harness(tmp_path, model, bridge=FakeBridge(delay=0.2))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, mid = h.start(cid)
            await until(lambda: h.bridge.calls)
            h.runtime.begin_drain(0)
            await h.runtime.wait(tid)
            paused = h.store.turn(tid)
            assert paused.status == "paused" and paused.outcome == "paused_update"
            saved = paused.extra["flags"]["after_update"]
            # the second half starts at the tool's answer, with no second call
            h.runtime.lift_drain()
            assert h.store.settle_paused(tid, status="paused", outcome="continued")
            assert not h.store.settle_paused(tid, status="paused", outcome="continued")
            assert h.store.conversation(cid).active_leaf_id == saved["parent_id"]
            return tid

    tid = run(go)
    assert len(model.requests) == 1 and h.bridge.finished == ["get_portfolio"]
    assert types(h.wire(cid))[-2:] == ["stonks.paused", "RUN_FINISHED"]
    assert _ending(h.wire(cid)) == ("success", "paused_update")
    assert [m.role for m in h.store.all_messages(cid)] == ["user", "assistant", "tool"]
    assert h.store.paused_for_update() == []
    assert h.store.turn(tid).outcome == "continued"


def test_the_second_half_knows_what_the_first_one_did():
    from stonks.assistant.chat_loop import TurnState

    first = TurnState(
        external_seen=True,
        tool_payloads=[{"toolCallId": "c1", "tool": "create_price_alert", "result": {"x": 1}}],
        changes=[{"summary": "Alert made", "toolCallId": "c1"}],
        draft_ids=["odr_1"],
    )
    second = TurnState.start(7, json.loads(json.dumps(first.carry())))
    assert second.leaf_id == 7 and second.external_seen
    assert second.tool_payloads == [{"toolCallId": "c1", "tool": "create_price_alert"}]
    assert second.changes == first.changes and second.draft_ids == ["odr_1"]
    assert TurnState.start(7).external_seen is False
