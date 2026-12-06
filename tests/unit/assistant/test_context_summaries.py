"""Context budget, structural shortening and summaries (design 6.7;
CHAT-MEM-3, CHAT-MEM-4, CHAT-MEM-5), and what a reload shows."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager

from stonks.assistant import summaries
from stonks.assistant.context import fit_history, shorten
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.model import ChatMessage

from .chat_support import harness, run


def test_shorten_keeps_valid_json_and_says_what_was_cut():
    value = {"rows": [{"t": i, "note": "x" * 50} for i in range(500)], "name": "book"}
    short = shorten(value, 3000)
    data = json.loads(short.text)
    assert short.trimmed and len(short.text) <= 3000
    assert data["rows"][-1] == {"truncated": True, "total": 500, "shown": len(data["rows"]) - 1}
    assert short.truncated_lists == ("rows",)
    small = shorten({"a": 1}, 3000)
    assert not small.trimmed and small.text == '{"a":1}'


def test_fit_history_drops_whole_old_turns_and_keeps_the_newest():
    turn = [ChatMessage("user", "q" * 3600), ChatMessage("assistant", "a" * 3600)]
    turns = [turn, turn, turn, [ChatMessage("user", "now")]]
    kept, dropped = fit_history(0, turns, context_tokens=5000, reserve_tokens=1000)
    assert dropped == 2 and kept[-1].content == "now" and kept[0].role == "user"


def test_a_summary_replaces_the_older_turns_in_the_prompt(tmp_path):
    model = FakeChatModel(turns=[Script(text=f"answer {i}") for i in range(4)])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            for i in range(3):
                tid, _ = h.start(cid, f"question {i}")
                await h.runtime.wait(tid)

            @asynccontextmanager
            async def slot():
                async with h.runtime.scheduler.slot("briefing"):
                    yield

            summarizer = FakeChatModel(turns=[Script(text="They asked about 0 and 1.")])
            result = await summaries.summarize(h.store, summarizer, cid, slot=slot)
            tid, _ = h.start(cid, "question 3")
            await h.runtime.wait(tid)
            return result, summarizer

    result, summarizer = run(go)
    assert result is not None and result[1] == "They asked about 0 and 1."
    sent = model.requests[-1][0]
    assert "They asked about 0 and 1." in sent[0].content
    texts = [m.content for m in sent[1:]]
    assert "question 0" not in texts and "question 3" in texts
    # the originals stay in the chat
    assert next(m.content for m in h.store.all_messages(cid) if m.role == "user") == "question 0"
    # the summary call offered no tools
    assert summarizer.requests[0][1] == []


def test_tool_rows_and_errors_stay_on_the_message_for_a_reload(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_portfolio", id="c1"),)), Script(error="HTTP 503 busy")]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)

    run(go)
    msgs = h.store.all_messages(cid)
    caller = next(m for m in msgs if m.tool_calls)
    (meta,) = caller.meta["tools"]
    assert meta["toolCallId"] == "c1" and meta["status"] == "done" and meta["label"]
    last = msgs[-1]
    assert last.role == "assistant" and last.status == "failed"
    assert last.meta["error"]["code"] == "model_overloaded"
