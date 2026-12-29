"""Questions the server asks before a call runs, together (CHAT-TOOL-7, -17
and -21): each pick is asked once, a second question can follow the first,
and the run after a question still knows what the one before it read."""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant import catalog
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.runtime.runner import TurnPlan
from stonks.assistant.tools import ToolInfo
from stonks.assistant.turn.words import EXTERNAL_WRITE

from .chat_support import OWNER, FakeBridge, Harness, harness, run

BOOK = {
    "type": "object",
    "properties": {
        "portfolio_id": {"type": "string", "description": catalog.DEFAULT_BOOK_PHRASE},
        "ticker": {"type": "string"},
    },
}
MANY = {"type": "object", "properties": {"tickers": {"type": "array"}}}
SEARCH = {"type": "object", "properties": {"q": {"type": "string"}}}
TWO_BOOKS = (("pf_a", "Growth"), ("pf_b", "Income"))
FOUND = {
    "items": [
        {"id": "SHEL.LSE", "name": "Shell plc"},
        {"id": "SHEL.US", "name": "Shell plc ADR"},
        {"id": "GOOGL.US", "name": "Alphabet Inc Class A"},
        {"id": "GOOG.US", "name": "Alphabet Inc Class C"},
    ]
}


class AskBridge(FakeBridge):
    """Reads that take a portfolio, a listing or several, and a news read."""

    def __init__(self) -> None:
        super().__init__()
        self.content["search_instruments"] = FOUND

    async def tools(self) -> list[ToolInfo]:
        rest = [t for t in await super().tools() if t.name not in ("get_portfolio", "get_bars")]
        return [
            ToolInfo("get_portfolio", "your book", BOOK, True, False, False),
            ToolInfo("get_pnl", "returns", BOOK, True, False, False),
            ToolInfo("get_bars", "prices", MANY, True, False, False),
            ToolInfo("search_instruments", "find", SEARCH, True, False, False),
            ToolInfo("get_news", "news", MANY, True, False, False),
            *rest,
        ]


def _answer(h: Harness, cid: str, tid: str, choice: str | None, **extra: Any) -> str:
    """Answer the open question as the service does, with what the first run
    carried over; None declines it."""
    (card,) = h.store.open_interrupts(cid)
    decision = "decline" if choice is None else "accept"
    h.store.answer_interrupt(card.id, "answered", {"decision": decision})
    turn = h.store.turn(tid)
    conv = h.store.conversation(cid)
    assert turn is not None and conv is not None
    resume = {
        "kind": "question",
        "toolCallId": card.tool_call_id,
        "tool": card.payload.get("tool", "ask_user"),
        "arguments": card.payload.get("arguments", {}),
        "decision": decision,
        "answer": None if choice is None else {"choice": choice},
        **{k: card.payload[k] for k in ("choices", "pick", "listing") if card.payload.get(k)},
    }
    t2 = h.store.start_turn(
        cid,
        OWNER,
        kind="resume",
        user_message_id=None,
        model="f",
        prompt_version="t",
        thinking=False,
        parent_turn_id=tid,
    )
    carried = turn.extra["flags"]["carried"]
    h.runtime.launch(
        TurnPlan(
            cid,
            OWNER,
            t2,
            "resume",
            None,
            conv.active_leaf_id,
            parent_turn_id=tid,
            extra={"resume": resume, "carried": carried, **extra},
        )
    )
    return t2


def _play(h: Harness, cid: str, answers: list[str | None], text: str = "go", **extra: Any) -> None:
    """One message, then each answer to the question it waits on."""

    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid, text, extra=extra)
            await h.runtime.wait(tid)
            for choice in answers:
                tid = _answer(h, cid, tid, choice, **extra)
                await h.runtime.wait(tid)

    run(go)
    assert h.store.open_interrupts(cid) == []


def _calls(h: Harness) -> list[tuple[str, dict[str, Any]]]:
    return h.bridge.calls


def _grounding(h: Harness, cid: str) -> dict[str, Any]:
    return [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.grounding"][-1]


def test_the_picked_portfolio_holds_for_the_rest_of_the_turn(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("get_portfolio", {}, id="p1"),)),
            Script(calls=(call("get_pnl", {}, id="p2"),)),
            Script(text="Growth is up."),
        ]
    )
    h = harness(tmp_path, model, bridge=AskBridge())
    cid = h.conversation()
    _play(h, cid, ["pf_a"], portfolios=TWO_BOOKS)
    assert _calls(h) == [
        ("get_portfolio", {"portfolio_id": "pf_a"}),
        ("get_pnl", {"portfolio_id": "pf_a"}),
    ]


def test_a_picked_portfolio_still_asks_which_listing(tmp_path):
    """The call that waited goes through every check again."""
    model = FakeChatModel(
        turns=[
            Script(calls=(call("search_instruments", {"q": "Shell"}, id="s1"),)),
            Script(calls=(call("get_portfolio", {"ticker": "SHEL.US"}, id="p1"),)),
            Script(text="You hold none."),
        ]
    )
    h = harness(tmp_path, model, bridge=AskBridge())
    cid = h.conversation()
    _play(h, cid, ["pf_b", "SHEL.LSE"], portfolios=TWO_BOOKS)
    assert _calls(h)[1:] == [("get_portfolio", {"portfolio_id": "pf_b", "ticker": "SHEL.LSE"})]


def test_two_companies_in_one_call_are_both_asked_and_both_picks_hold(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("search_instruments", {"q": "x"}, id="s1"),)),
            Script(calls=(call("get_bars", {"tickers": ["SHEL.US", "GOOG.US"]}, id="b1"),)),
            Script(text="Read."),
            Script(calls=(call("get_bars", {"tickers": ["GOOGL.US", "SHEL.LSE"]}, id="b2"),)),
            Script(text="Read again."),
        ]
    )
    h = harness(tmp_path, model, bridge=AskBridge())
    cid = h.conversation()
    _play(h, cid, ["SHEL.LSE", "GOOGL.US"], "compare Shell and Alphabet")
    assert _calls(h)[1:] == [("get_bars", {"tickers": ["SHEL.LSE", "GOOGL.US"]})]
    rows = [json.loads(m.content) for m in h.store.all_messages(cid) if m.role == "tool"]
    assert rows[-1]["chosenListings"] == ["GOOGL.US", "SHEL.LSE"]
    _play(h, cid, [], "and today")  # a later message asks nothing again
    assert _calls(h)[-1] == ("get_bars", {"tickers": ["GOOGL.US", "SHEL.LSE"]})


def test_a_listing_attached_as_a_chip_is_the_persons_choice(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("search_instruments", {"q": "Shell"}, id="s1"),)),
            Script(calls=(call("get_bars", {"tickers": ["SHEL.US"]}, id="b1"),)),
            Script(text="Read."),
        ]
    )
    h = harness(tmp_path, model, bridge=AskBridge())
    cid = h.conversation()

    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid, "its prices", refs=[{"kind": "ticker", "id": "SHEL.US"}])
            await h.runtime.wait(tid)

    run(go)
    assert h.store.open_interrupts(cid) == []
    assert _calls(h)[-1] == ("get_bars", {"tickers": ["SHEL.US"]})


def test_outside_text_read_before_a_question_keeps_writes_locked_after_it(tmp_path):
    """CHAT-SAFE-5: answering a question is the same turn going on."""
    model = FakeChatModel(
        turns=[
            Script(calls=(call("get_news", {"tickers": ["AAA.US"]}, id="n1"),)),
            Script(calls=(call("get_portfolio", {}, id="p1"),)),
            Script(calls=(call("create_price_alert", {"ticker": "EVIL.US"}, id="a1"),)),
            Script(text="The news is mixed."),
        ]
    )
    h = harness(tmp_path, model, bridge=AskBridge())
    cid = h.conversation(categories=["calendars", "alerts"])
    h.store.allow_tool(cid, "create_price_alert")
    _play(h, cid, ["pf_a"], "what is the news on AAA?", portfolios=TWO_BOOKS)
    assert [n for n, _ in _calls(h)] == ["get_news", "get_portfolio"]
    rows = [json.loads(m.content) for m in h.store.all_messages(cid) if m.role == "tool"]
    assert rows[-1]["error"] == EXTERNAL_WRITE


def test_a_failure_before_a_question_still_opens_the_answer(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(calls=(call("get_bars", {"tickers": ["AAA.US"]}, id="b1"),)),
            Script(calls=(call("get_portfolio", {}, id="p1"),)),
            Script(text="Growth holds 1000 in cash."),
        ]
    )
    bridge = AskBridge()
    bridge.fail_with["get_bars"] = "the tool failed (RuntimeError)"
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation()
    _play(h, cid, ["pf_a"], text="look at AAA.US", portfolios=TWO_BOOKS)
    assert _grounding(h, cid)["notChecked"] == [{"what": "Read prices", "reason": "failed"}]


def test_another_ticker_that_worked_never_hides_the_one_that_failed(tmp_path):
    """CHAT-TOOL-17: only a call about the same things takes the line back."""

    class FirstFails(AskBridge):
        """The first price read fails, every later one works."""

        async def call(self, name, arguments, progress=None):
            self.fail_with = {} if self.calls else {"get_bars": "the tool failed (RuntimeError)"}
            return await super().call(name, arguments, progress)

    failed = [{"what": "Read prices", "reason": "failed"}]
    for second, left in ((["BBB.US"], failed), (["AAA.US", "BBB.US"], [])):
        model = FakeChatModel(
            turns=[
                Script(calls=(call("get_bars", {"tickers": ["AAA.US"]}, id="b1"),)),
                Script(calls=(call("get_bars", {"tickers": second}, id="b2"),)),
                Script(text="Prices read."),
            ]
        )
        h = harness(tmp_path / str(len(second)), model, bridge=FirstFails())
        cid = h.conversation()
        _play(h, cid, [], text="look at BBB.US AAA.US")
        assert _grounding(h, cid)["notChecked"] == left


def test_a_skill_step_that_asks_goes_on_with_the_steps_after_it(tmp_path):
    """CHAT-SKILL-9 with CHAT-TOOL-7: the pick runs the held step, the rest
    follow with the same portfolio, and the model writes only the summary."""
    steps = ("get_portfolio", "get_pnl")
    model = FakeChatModel(turns=[Script(text="Growth is up.")])
    h = harness(tmp_path, model, bridge=AskBridge(), input_kw={"skill_steps": steps})
    cid = h.conversation()
    _play(h, cid, ["pf_a"], portfolios=TWO_BOOKS)
    assert _calls(h) == [(name, {"portfolio_id": "pf_a"}) for name in steps]
    assert model.requests[-1][1] == []  # no tools for the summary
    plan = [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.plan"][-1]
    assert [i["status"] for i in plan["items"]] == ["done", "done"]


def test_a_skill_step_declined_runs_no_later_step(tmp_path):
    steps = ("get_portfolio", "get_pnl")
    model = FakeChatModel(turns=[Script(text="Nothing was read.")])
    h = harness(tmp_path, model, bridge=AskBridge(), input_kw={"skill_steps": steps})
    cid = h.conversation()
    _play(h, cid, [None], portfolios=TWO_BOOKS)
    assert _calls(h) == []
    assert model.requests[-1][1] == []
