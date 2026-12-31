"""Tools and agent steps (CHAT-TOOL-7, -8, -9, -11, -12, -13).

Bad calls get one tool error each and the turn goes on, a repeated call
ends the turn with a summary, tool markup in text never shows raw, a call
that would guess between portfolios asks instead, and a research write
names its inverse for Undo.
"""

from __future__ import annotations

import json
from typing import Any

from stonks.assistant import catalog
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.model import ModelTurn
from stonks.assistant.tools import ToolInfo, ToolOutcome
from stonks.assistant.turn.words import MARKUP_RETRY

from .chat_support import FakeBridge, StreamModel, harness, run

BOOK = {
    "type": "object",
    "properties": {
        "portfolio_id": {
            "type": "string",
            "description": f"one of yours; {catalog.DEFAULT_BOOK_PHRASE}",
        },
        "ticker": {"type": "string"},
    },
}
TWO_BOOKS = (("pf_a", "Growth"), ("pf_b", "Income"))


class BookBridge(FakeBridge):
    """get_portfolio takes a portfolio id, as the real tool does."""

    async def tools(self) -> list[ToolInfo]:
        rest = [t for t in await super().tools() if t.name != "get_portfolio"]
        return [ToolInfo("get_portfolio", "your book", BOOK, True, False, False), *rest]


def _tool_rows(h, cid) -> list[dict[str, Any]]:
    return [json.loads(m.content) for m in h.store.all_messages(cid) if m.role == "tool"]


def _ending(h, cid) -> str:
    last = next(w for w in reversed(h.wire(cid)) if w["type"] in ("RUN_FINISHED", "RUN_ERROR"))
    return last["result"]["ending"] if last["type"] == "RUN_FINISHED" else last["code"]


def _go(h, cid, extra: dict[str, Any] | None = None, text: str = "hello") -> str:
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text, extra=extra)
            await h.runtime.wait(tid)
        return tid

    return run(go)


# ---- CHAT-TOOL-11 -------------------------------------------------------------------


def test_three_bad_calls_in_one_step_get_one_error_each_and_the_turn_goes_on(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(
                calls=(
                    call("get_bars", {"_raw": "{ticker: AAPL"}, id="bad_json"),
                    call("get_bars", {"ticker": 5}, id="bad_schema"),
                    call("make_coffee", {}, id="unknown"),
                )
            ),
            Script(text="I could not read those."),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid)
    assert h.bridge.calls == []
    rows = [m for m in h.store.all_messages(cid) if m.role == "tool"]
    assert [r.tool_call_id for r in rows] == ["bad_json", "bad_schema", "unknown"]
    errors = [json.loads(r.content)["error"] for r in rows]
    assert "not valid JSON" in errors[0]
    assert "do not fit" in errors[1]
    assert "not one the assistant can use" in errors[2]
    assert _ending(h, cid) == "answered"
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.content == "I could not read those."


# ---- CHAT-TOOL-12 -------------------------------------------------------------------


def test_a_loop_ends_with_a_plain_summary_not_an_error(tmp_path):
    same = Script(calls=(call("get_bars", {"ticker": "AAPL.US"}),))
    model = FakeChatModel(turns=[same, same, same, Script(text="AAPL closed at 190.")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    tid = _go(h, cid, text="look at AAPL.US")
    assert _ending(h, cid) == "loop_detected"
    assert h.store.turn(tid).status == "done"
    assert not any(w["type"] == "RUN_ERROR" for w in h.wire(cid))
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.role == "assistant" and leaf.content == "AAPL closed at 190."


# ---- CHAT-TOOL-13 -------------------------------------------------------------------


def test_markup_that_is_not_a_call_retries_once_with_a_correction(tmp_path):
    model = StreamModel(
        calls=[
            ["```tool_code\nprint(get_portfolio())\n```", ModelTurn(text="", finish_reason="stop")],
            ["Cash 1000.", ModelTurn(text="Cash 1000.", finish_reason="stop")],
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid)
    assert len(model.requests) == 2
    assert model.requests[1][-1].content == MARKUP_RETRY
    text = "".join(w["delta"] for w in h.wire(cid) if w["type"] == "TEXT_MESSAGE_CONTENT")
    assert text == "Cash 1000."
    assert "tool_code" not in text and "get_portfolio" not in text


def test_function_markup_becomes_a_real_call(tmp_path):
    model = StreamModel(
        calls=[
            [
                'Checking. <function=get_bars>{"ticker": "AAPL.US"}</function>',
                ModelTurn(text="", finish_reason="stop"),
            ],
            ["Done.", ModelTurn(text="Done.", finish_reason="stop")],
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, text="look at AAPL.US")
    assert h.bridge.calls == [("get_bars", {"ticker": "AAPL.US"})]
    text = "".join(w["delta"] for w in h.wire(cid) if w["type"] == "TEXT_MESSAGE_CONTENT")
    assert "<function=" not in text


# ---- CHAT-TOOL-7 --------------------------------------------------------------------


def test_with_two_portfolios_a_call_that_names_none_asks_which_with_chips(tmp_path):
    model = FakeChatModel(turns=[Script(calls=(call("get_portfolio", {}, id="c1"),))])
    h = harness(tmp_path, model, bridge=BookBridge())
    cid = h.conversation()
    _go(h, cid, {"portfolios": TWO_BOOKS})
    assert h.bridge.calls == []
    assert _ending(h, cid) == "awaiting_input"
    (card,) = h.store.open_interrupts(cid)
    assert card.kind == "question" and card.tool_call_id == "c1"
    assert card.payload["kind"] == "choices"
    assert card.payload["choices"] == [
        {"id": "pf_a", "label": "Growth"},
        {"id": "pf_b", "label": "Income"},
    ]
    assert card.payload["tool"] == "get_portfolio" and card.payload["pick"] == "portfolio_id"


def test_the_chosen_portfolio_runs_the_waiting_call(tmp_path):
    model = FakeChatModel(turns=[Script(text="Growth holds 1000 in cash.")])
    h = harness(tmp_path, model, bridge=BookBridge())
    cid = h.conversation()
    resume = {
        "kind": "question",
        "toolCallId": "c1",
        "tool": "get_portfolio",
        "arguments": {},
        "pick": "portfolio_id",
        "decision": "accept",
        "answer": {"choice": "pf_a"},
    }
    _go(h, cid, {"resume": resume, "portfolios": TWO_BOOKS})
    assert h.bridge.calls == [("get_portfolio", {"portfolio_id": "pf_a"})]


def test_a_portfolio_not_offered_is_refused(tmp_path):
    model = FakeChatModel(turns=[Script(text="ok")])
    h = harness(tmp_path, model, bridge=BookBridge())
    cid = h.conversation()
    resume = {
        "kind": "question",
        "toolCallId": "c1",
        "tool": "get_portfolio",
        "arguments": {},
        "pick": "portfolio_id",
        "decision": "accept",
        "answer": {"choice": "pf_someone_else"},
    }
    _go(h, cid, {"resume": resume, "portfolios": TWO_BOOKS})
    assert h.bridge.calls == []
    assert "did not choose" in _tool_rows(h, cid)[0]["error"]


def test_one_portfolio_a_named_one_or_a_pinned_chat_never_asks(tmp_path):
    for extra, args in (
        ({"portfolios": TWO_BOOKS[:1]}, {}),
        ({"portfolios": TWO_BOOKS}, {"portfolio_id": "pf_b"}),
        ({"portfolios": TWO_BOOKS, "portfolio_id": "pf_a"}, {}),
    ):
        model = FakeChatModel(
            turns=[Script(calls=(call("get_portfolio", args),)), Script(text="x")]
        )
        h = harness(tmp_path / str(len(extra)) / str(len(args)), model, bridge=BookBridge())
        cid = h.conversation()
        _go(h, cid, extra)
        assert len(h.bridge.calls) == 1, extra
        assert h.store.open_interrupts(cid) == []


def test_a_tool_without_a_portfolio_argument_never_asks(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_bars", {"ticker": "A"}),)), Script(text="x")]
    )
    h = harness(tmp_path, model, bridge=BookBridge())
    cid = h.conversation()
    _go(h, cid, {"portfolios": TWO_BOOKS}, text="look at $A")
    assert h.bridge.calls == [("get_bars", {"ticker": "A"})]


def test_a_read_of_every_portfolio_when_none_is_named_never_asks(tmp_path):
    every = {"type": "object", "properties": {"portfolio_id": {"type": "string"}}}

    class EveryBridge(FakeBridge):
        async def tools(self) -> list[ToolInfo]:
            rest = [t for t in await super().tools() if t.name != "get_portfolio"]
            return [ToolInfo("get_portfolio", "all books", every, True, False, False), *rest]

    model = FakeChatModel(turns=[Script(calls=(call("get_portfolio", {}),)), Script(text="x")])
    h = harness(tmp_path, model, bridge=EveryBridge())
    cid = h.conversation()
    _go(h, cid, {"portfolios": TWO_BOOKS})
    assert h.bridge.calls == [("get_portfolio", {})]


def test_the_mcp_portfolio_argument_still_says_it_defaults_to_your_own_book():
    from pydantic import TypeAdapter

    from stonks.mcp.tools.common import PortfolioId

    assert catalog.defaults_to_own_book(TypeAdapter(PortfolioId).json_schema())


# ---- CHAT-TOOL-8 --------------------------------------------------------------------


def test_a_question_never_asks_for_a_secret():
    for args in (
        {"prompt": "What is your password?", "kind": "choices", "choices": [{"id": "a"}]},
        {"prompt": "One more thing", "kind": "form", "fields": [{"id": "x", "label": "2FA code"}]},
        {"prompt": "Key", "kind": "form", "fields": [{"id": "api_key", "label": "Key"}]},
    ):
        assert catalog.question_problem(args) is not None, args
    ok = {"prompt": "Which listing?", "kind": "choices", "choices": [{"id": "us", "label": "US"}]}
    assert catalog.question_problem(ok) is None


# ---- CHAT-TOOL-9 --------------------------------------------------------------------


def test_a_research_write_names_its_inverse_for_undo():
    assert catalog.undo_call("create_price_alert", {"id": "alr_1"}) == (
        "delete_price_alert",
        {"alert_id": "alr_1", "confirm": True},
    )
    assert catalog.undo_call("run_backtest", {"id": "job_1"}) == ("cancel_job", {"job_id": "job_1"})
    assert catalog.undo_call("create_draft", {"id": "d1"}) is None
    assert catalog.undo_call("create_price_alert", {"no": "id"}) is None
    assert catalog.undo_call("create_price_alert", "text") is None


def test_undo_shows_only_when_the_result_names_what_to_undo():
    with_id = catalog.change_summary("create_price_alert", {"ticker": "A"}, {"id": "alr_1"})
    without = catalog.change_summary("create_price_alert", {"ticker": "A"}, {})
    assert with_id is not None and with_id["undo"] is True
    assert without is not None and without["undo"] is False


# ---- CHAT-TOOL-4, CHAT-TOOL-5 --------------------------------------------------------


class BigBridge(FakeBridge):
    """get_bars answers with more text than the model may see."""

    async def call(self, name, arguments, progress=None):
        out = await super().call(name, arguments, progress)
        if name == "get_bars":
            return ToolOutcome(ok=True, content={"rows": ["x" * 50] * 100})
        return out


def _metas(h, cid) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for w in h.wire(cid):
        if w["type"] == "CUSTOM" and w["name"] == "stonks.tool_meta":
            out.setdefault(w["value"]["toolCallId"], {}).update(w["value"])
    return out


def test_a_trimmed_result_says_how_much_the_model_saw_and_keeps_the_whole(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_bars", {"ticker": "A"}, id="b1"),)), Script(text="x")]
    )
    h = harness(tmp_path, model, bridge=BigBridge(), max_tool_result_chars=1000)
    cid = h.conversation()
    _go(h, cid, text="look at $A")
    trimmed = _metas(h, cid)["b1"]["trimmed"]
    assert trimmed["shownChars"] <= 1000 < trimmed["totalChars"]
    seen = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    assert len(seen.content) <= 1000 + 200
    stored = h.store.tool_result("b1")
    assert stored is not None and stored[1]["result"] == {"rows": ["x" * 50] * 100}


def test_each_card_says_whether_it_reads_or_changes_data(tmp_path):
    model = FakeChatModel(
        turns=[
            Script(
                calls=(
                    call("get_bars", {"ticker": "A"}, id="r1"),
                    call("create_price_alert", {"ticker": "A"}, id="w1"),
                )
            ),
            Script(text="x"),
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["alerts"])
    _go(h, cid, text="look at $A T0 T1 T2 T3 T4 T5 T6")
    metas = _metas(h, cid)
    assert metas["r1"]["badge"] == "reads"
    assert metas["w1"]["badge"] == "changes"


# ---- CHAT-MEM-4 ---------------------------------------------------------------------


def test_the_model_reads_the_newest_rows_of_a_long_series(tmp_path):
    bars = [{"timestamp": f"day {i}", "close": float(i), "note": "x" * 40} for i in range(50)]
    bridge = FakeBridge()
    bridge.content["get_bars"] = {"ticker": "AAPL.US", "bars": bars}
    model = FakeChatModel(
        turns=[Script(calls=(call("get_bars", {"ticker": "AAPL.US"}),)), Script(text="Done.")]
    )
    h = harness(tmp_path, model, bridge=bridge, max_tool_result_chars=1500)
    cid = h.conversation()
    _go(h, cid, text="look at AAPL.US")
    marker, *kept = _tool_rows(h, cid)[0]["result"]["bars"]
    assert marker["truncated"] is True and marker["total"] == 50
    assert kept[-1]["close"] == 49.0
