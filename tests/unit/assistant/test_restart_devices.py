"""Restart recovery and several devices (CHAT-FAIL-20, CHAT-FAIL-4, design 6.1)."""

from __future__ import annotations

import json

import anyio

from stonks.assistant.chat_store import TurnBusy
from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.model import ToolCall
from stonks.assistant.runtime.recovery import recover

from .chat_support import OWNER, StreamModel, harness, run


def test_a_restart_interrupts_running_turns_and_answers_open_calls(tmp_path):
    h = harness(tmp_path, FakeChatModel())
    cid = h.conversation()
    tid = h.store.start_turn(
        cid,
        OWNER,
        kind="message",
        user_message_id=None,
        model="m",
        prompt_version="t",
        thinking=False,
    )
    user = h.store.add_message(cid, "user", "hi", parent_id=None, turn_id=tid)
    h.store.add_message(
        cid,
        "assistant",
        "Partial",
        parent_id=user,
        turn_id=tid,
        status="streaming",
        tool_calls=(ToolCall("c1", "get_portfolio", {}),),
    )
    h.store.enqueue(cid, OWNER, "c-00000002", "next", [], [], None)
    item = h.store.queued(cid)[0]
    h.store.set_queue_state(item.id, "starting")

    assert recover(h.store, h.events) == 1
    turn = h.store.turn(tid)
    assert turn.status == "interrupted" and turn.outcome == "interrupted"
    msgs = h.store.all_messages(cid)
    assert msgs[1].status == "interrupted" and msgs[1].content == "Partial"
    tool = msgs[-1]
    assert tool.tool_call_id == "c1" and json.loads(tool.content)["error"] == "cancelled"
    # nothing starts by itself after a restart: the queue is held
    assert h.store.queued(cid)[0].state == "queued"
    assert h.store.conversation(cid).queue_hold == "error"
    wire = h.wire(cid)
    assert wire[-1]["type"] == "RUN_FINISHED" and wire[-1]["result"]["ending"] == "interrupted"
    # the person may start again
    h.store.start_turn(
        cid,
        OWNER,
        kind="message",
        user_message_id=None,
        model="m",
        prompt_version="t",
        thinking=False,
    )


def test_one_running_turn_per_person(tmp_path):
    h = harness(tmp_path, FakeChatModel())
    a, b = h.conversation(), h.conversation()
    h.store.start_turn(
        a,
        OWNER,
        kind="message",
        user_message_id=None,
        model="m",
        prompt_version="t",
        thinking=False,
    )
    try:
        h.store.start_turn(
            b,
            OWNER,
            kind="message",
            user_message_id=None,
            model="m",
            prompt_version="t",
            thinking=False,
        )
    except TurnBusy:
        pass
    else:
        raise AssertionError("a second running turn was allowed")


def test_a_second_device_attaches_mid_turn_and_sees_the_rest(tmp_path):
    model = StreamModel(calls=[["one ", ("sleep", 0.3), "two"]])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await anyio.sleep(0.15)
            h.events.flush(cid)
            seen = h.events.last_seq(cid)
            sub = h.events.open(cid, seen)
            got = []
            with anyio.fail_after(5):
                while True:
                    body = await sub.next(wait_seconds=5)
                    got.append(body)
                    if body["type"] in ("RUN_FINISHED", "RUN_ERROR"):
                        break
            sub.close()
            await h.runtime.wait(tid)
            return seen, got

    seen, got = run(go)
    assert got[0]["seq"] == seen + 1
    assert "two" in "".join(w.get("delta", "") for w in got)


def test_a_dropped_connection_does_not_stop_the_turn(tmp_path):
    h = harness(tmp_path, FakeChatModel(turns=[Script(text="still answered", delay=0.2)]))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            sub = h.events.open(cid, 0)
            sub.close()  # the browser went away
            await h.runtime.wait(tid)
            return tid

    tid = run(go)
    assert h.store.turn(tid).status == "done"
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.content == "still answered"
