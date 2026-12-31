"""A turn that runs with nobody there (a task, a briefing) never waits for an
answer (CHAT-TASK-3): a question is refused with what to do instead, so the
turn always ends with an answer."""

from __future__ import annotations

import json

from stonks.assistant.fake import FakeChatModel, Script, call

from .chat_support import run
from .test_chat_questions import TWO_BOOKS, AskBridge, harness


def _rows(h, cid: str) -> list[dict]:
    return [json.loads(m.content) for m in h.store.all_messages(cid) if m.role == "tool"]


def _ask(tmp_path, *scripts: Script, unattended: bool = True):
    bridge = AskBridge()
    model = FakeChatModel(list(scripts))
    h = harness(tmp_path, model, bridge=bridge, input_kw={"unattended": unattended})
    cid = h.store.create("usr_alice").id

    async def go() -> str:
        async with h.runtime.serve():
            tid, _ = h.start(cid, "how am I doing?", extra={"portfolios": TWO_BOOKS})
            await h.runtime.wait(tid)
            return tid

    turn = h.store.turn(run(go))
    assert turn is not None
    return h, cid, bridge, turn


def test_a_read_with_no_portfolio_is_told_to_name_each_one(tmp_path):
    h, cid, bridge, turn = _ask(
        tmp_path,
        Script(calls=(call("get_portfolio", id="c1"),)),
        Script(calls=(call("get_portfolio", {"portfolio_id": "pf_b"}, id="c2"),)),
        Script(text="Income holds 1000 in cash."),
    )
    assert turn.outcome == "answered" and h.store.open_interrupts(cid) == []
    refused, read = _rows(h, cid)
    assert refused["ok"] is False
    assert "pf_a (Growth)" in refused["error"] and "pf_b (Income)" in refused["error"]
    assert read["ok"] is True and bridge.calls == [("get_portfolio", {"portfolio_id": "pf_b"})]


def test_a_question_to_the_person_is_refused(tmp_path):
    h, cid, _, turn = _ask(
        tmp_path,
        Script(calls=(call("ask_user", {"prompt": "Which one?", "kind": "text"}, id="q1"),)),
        Script(text="I took both."),
    )
    assert turn.outcome == "answered" and h.store.open_interrupts(cid) == []
    assert "Nobody can answer" in _rows(h, cid)[0]["error"]


def test_a_listing_the_model_names_is_read_without_a_question(tmp_path):
    h, cid, bridge, turn = _ask(
        tmp_path,
        Script(calls=(call("search_instruments", {"q": "shell"}, id="s1"),)),
        Script(calls=(call("get_bars", {"tickers": ["SHEL.LSE"]}, id="b1"),)),
        Script(text="Read in London."),
    )
    assert turn.outcome == "answered" and h.store.open_interrupts(cid) == []
    assert ("get_bars", {"tickers": ["SHEL.LSE"]}) in bridge.calls


def test_with_a_person_there_the_question_still_waits(tmp_path):
    h, cid, _, turn = _ask(
        tmp_path, Script(calls=(call("get_portfolio", id="c1"),)), unattended=False
    )
    assert turn.outcome == "awaiting_input" and len(h.store.open_interrupts(cid)) == 1
