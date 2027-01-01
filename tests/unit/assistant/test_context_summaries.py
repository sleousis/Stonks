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


# ---- long chats ----------------------------------------------------------------------------


def _long_chat(h, turns: list[tuple[str, str]]) -> str:
    cid = h.conversation()
    _say(h, cid, turns)
    return cid


def _say(h, cid: str, turns: list[tuple[str, str]]) -> None:
    for question, answer in turns:
        for role, text in (("user", question), ("assistant", answer)):
            leaf = h.store.conversation(cid).active_leaf_id
            h.store.add_message(cid, role, text, parent_id=leaf)


def _summarize(h, cid: str, *answers: str, **options):
    """One summary: ``(result, what the model read in each call)``."""
    model = FakeChatModel(turns=[Script(text=a) for a in answers])

    @asynccontextmanager
    async def slot():
        yield

    async def go():
        return await summaries.summarize(h.store, model, cid, slot=slot, **options)

    return run(go), [messages[-1].content for messages, *_ in model.requests]


def _path(h, cid: str):
    return h.store.path(cid, h.store.conversation(cid).active_leaf_id)


def test_a_second_summary_reads_the_first_one_and_only_what_came_after(tmp_path):
    h = harness(tmp_path, FakeChatModel())
    cid = _long_chat(h, [(f"question {i}", "a" * 400) for i in range(8)])
    first, _ = _summarize(h, cid, "I own a house. SUMMARY ONE")
    assert first is not None
    _say(h, cid, [(f"question {i}", "a" * 400) for i in range(8, 16)])
    second, (read,) = _summarize(h, cid, "SUMMARY TWO")
    assert second is not None and second[0] > first[0]
    assert "SUMMARY ONE" in read
    assert "question 0" not in read and "question 7" in read


def test_a_chat_too_long_for_one_call_is_read_in_parts_from_its_start(tmp_path):
    h = harness(tmp_path, FakeChatModel())
    turns = [("I am saving for a house", "noted")]
    turns += [(f"question {i}", "a" * 3000) for i in range(60)]
    cid = _long_chat(h, turns)
    result, reads = _summarize(h, cid, "saving for a house", "still a house", "and a house")
    assert result is not None and len(reads) >= 2
    assert "I am saving for a house" in reads[0]
    assert "saving for a house" in reads[1]  # the part before is carried on
    assert all(len(r) < 61_000 for r in reads)
    everything = "".join(reads)
    kept = _path(h, cid)
    for m in kept[: [m.id for m in kept].index(result[0]) + 1]:
        if m.role == "user":
            assert m.content in everything


def test_a_small_window_gets_smaller_parts(tmp_path):
    h = harness(tmp_path, FakeChatModel())
    cid = _long_chat(h, [(f"question {i}", "a" * 3000) for i in range(16)])
    _, reads = _summarize(h, cid, *["so far"] * 8, context_tokens=8192)
    assert len(reads) > 1 and max(map(len, reads)) < 14_000


def test_the_cut_goes_by_size_not_by_the_number_of_messages(tmp_path):
    """Small early turns and a few large late ones: half the messages would
    free next to nothing, and the next answer would start another summary."""
    h = harness(tmp_path, FakeChatModel())
    turns = [(f"small {i}", "ok") for i in range(10)]
    turns += [(f"large {i}", "a" * 8000) for i in range(4)]
    cid = _long_chat(h, turns)
    result, _ = _summarize(h, cid, "short")
    assert result is not None
    path = _path(h, cid)
    kept = path[[m.id for m in path].index(result[0]) + 1 :]
    size = sum(len(m.content) for m in path)
    assert sum(len(m.content) for m in kept) <= size * 0.55
    assert [m.content for m in kept if m.role == "user"][-1] == "large 3"


def test_an_automatic_summary_runs_only_when_it_frees_enough(tmp_path):
    h = harness(tmp_path, FakeChatModel())
    turns = [(f"q {i}", "ok") for i in range(6)] + [("the big one", "a" * 40_000)]
    cid = _long_chat(h, turns)
    result, reads = _summarize(h, cid, "never", min_tokens=2000)
    assert result is None and reads == []
    # asked for by the person it still runs
    result, _ = _summarize(h, cid, "done")
    assert result is not None


def test_a_summary_of_a_later_stretch_is_never_read_as_the_start(tmp_path):
    h = harness(tmp_path, FakeChatModel())
    cid = _long_chat(h, [(f"question {i}", "a" * 400) for i in range(8)])
    middle = next(m for m in _path(h, cid) if m.content == "question 5")
    done, _ = _summarize(h, cid, "LATER PART", from_message_id=middle.id)
    assert done is not None
    _say(h, cid, [(f"question {i}", "a" * 400) for i in range(8, 12)])
    result, (read,) = _summarize(h, cid, "ALL OF IT")
    assert result is not None
    assert read.index("question 0") < read.index("LATER PART")
    assert "Earlier summary" not in read and "question 6" not in read


def test_a_cut_never_parts_a_tool_call_from_its_result(tmp_path):
    h = harness(tmp_path, FakeChatModel())
    cid = _long_chat(h, [(f"question {i}", "a" * 100) for i in range(4)])
    leaf = h.store.conversation(cid).active_leaf_id
    asked = h.store.add_message(cid, "user", "and the bars?", parent_id=leaf)
    calls = h.store.add_message(
        cid, "assistant", "", parent_id=asked, tool_calls=(call("get_bars", id="t1"),)
    )
    h.store.add_message(
        cid, "tool", "b" * 4000, parent_id=calls, tool_call_id="t1", tool_name="get_bars"
    )
    _say(h, cid, [("thanks", "a" * 3900), ("last", "ok")])
    result, _ = _summarize(h, cid, "short")
    assert result is not None
    path = _path(h, cid)
    after = path[[m.id for m in path].index(result[0]) + 1]
    assert after.role == "user"
