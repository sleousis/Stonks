"""The grounding check inside a chat turn (CHAT-GRND-1 to CHAT-GRND-9): the
answer's figures go out as ``stonks.grounding``, stay on the message for a
reload and fill the turn's metrics. A past-date question passes ``as_of``."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from typing import Any

from stonks.assistant.model import ModelTurn, ToolCall
from stonks.assistant.tools import Progress, ToolInfo, ToolOutcome

from .chat_support import OBJ, FakeBridge, StreamModel, harness, run

AS_OF = {
    "type": "object",
    "properties": {"as_of": {"type": "string"}, "exchange": {"type": "string"}},
}


class PitBridge(FakeBridge):
    async def tools(self) -> list[ToolInfo]:
        base = [t for t in await super().tools() if t.name != "get_portfolio"]
        return [
            *base,
            ToolInfo("get_portfolio", "your book on a day", AS_OF, True, False, False),
            ToolInfo("search_instruments", "find", OBJ, True, False, False),
        ]

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        if name in ("get_portfolio", "search_instruments"):
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(ok=True, content={"advancers": 312, "as_of": arguments.get("as_of")})
        return await super().call(name, arguments, progress)


def _tool_then(text: str, *calls: ToolCall) -> list[list[Any]]:
    return [
        [ModelTurn(text="", tool_calls=calls, finish_reason="tool_calls")],
        [text, ModelTurn(text=text, finish_reason="stop")],
    ]


def _turn(h, cid: str, text: str, attachments: Sequence[str] = ()) -> str:
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text, attachments=attachments)
            await h.runtime.wait(tid)
        return tid

    return run(go)


def _grounding(h, cid: str) -> list[dict[str, Any]]:
    return [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.grounding"]


def test_an_answer_gets_its_grounding_event_meta_and_metrics(tmp_path):
    model = StreamModel(
        calls=_tool_then(
            "Cash is 1,000 and the Sharpe is 1.87.", ToolCall("c1", "get_portfolio", {})
        )
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    tid = _turn(h, cid, "how is my book?")
    [g] = _grounding(h, cid)
    answer = [m for m in h.store.all_messages(cid) if m.role == "assistant" and m.content][-1]
    assert g["messageId"] == answer.id and g["state"] == "checked"
    by_text = {f["text"]: f for f in g["figures"]}
    assert by_text["1,000"]["status"] == "verified"
    assert by_text["1,000"]["source"]["toolCallId"] == "c1"
    assert by_text["1.87"]["status"] == "unverified"
    assert answer.meta["grounding"] == g
    row = h.store.turn(tid)
    assert row is not None and row.extra["grounding_outcome"] == "flagged"
    assert row.extra["unverified_share"] == 0.5


def test_a_reply_without_tools_still_marks_its_figures(tmp_path):
    text = "The index rose 4.2% in 2026."
    model = StreamModel(calls=[[text, ModelTurn(text=text, finish_reason="stop")]])
    h = harness(tmp_path, model, model_cutoff="2025-01-31")
    cid = h.conversation()
    _turn(h, cid, "news?")
    [g] = _grounding(h, cid)
    assert [f["status"] for f in g["figures"]] == ["unverified"]
    assert [m["text"] for m in g["memoryClaims"]] == ["2026"]


def test_a_past_date_question_passes_as_of_and_labels_the_rest(tmp_path):
    model = StreamModel(
        calls=_tool_then(
            "As known on 2025-06-30, 312 stocks rose.",
            ToolCall("b1", "get_portfolio", {"exchange": "US"}),
            ToolCall("s1", "search_instruments", {"ticker": "AAPL"}),
        )
    )
    bridge = PitBridge()
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation()
    _turn(h, cid, "How was AAPL in my book on 2025-06-30?")
    calls = dict(bridge.calls)
    assert calls["get_portfolio"] == {"exchange": "US", "as_of": "2025-06-30"}
    assert calls["search_instruments"] == {"ticker": "AAPL"}
    [g] = _grounding(h, cid)
    assert g["asKnownOn"] == "2025-06-30"
    assert g["stale"] is None
    assert any(
        n == {"what": "Search tickers", "reason": "uses today's data"} for n in g["notChecked"]
    )
    assert not any("ortfolio" in n["what"] for n in g["notChecked"])
    assert g["figures"] == [
        {
            "text": "312",
            "occurrence": 0,
            "status": "verified",
            "source": g["figures"][0]["source"],
        }
    ]


def test_a_question_about_today_passes_no_as_of(tmp_path):
    model = StreamModel(
        calls=_tool_then("312 rose.", ToolCall("b1", "get_portfolio", {"exchange": "US"}))
    )
    bridge = PitBridge()
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation()
    _turn(h, cid, "How is my book today?")
    assert bridge.calls == [("get_portfolio", {"exchange": "US"})]
    [g] = _grounding(h, cid)
    assert "asKnownOn" not in g


def test_a_failing_check_sends_timed_out_and_never_breaks_the_turn(tmp_path, monkeypatch):
    from stonks.assistant.turn import grounding

    def boom(*a: Any, **k: Any) -> dict[str, Any]:
        raise RuntimeError("x")

    monkeypatch.setattr(grounding, "build_grounding", boom)
    model = StreamModel(calls=_tool_then("Cash 1,000.", ToolCall("c1", "get_portfolio", {})))
    h = harness(tmp_path, model)
    cid = h.conversation()
    tid = _turn(h, cid, "cash?")
    [g] = _grounding(h, cid)
    assert g["state"] == "timed_out"
    row = h.store.turn(tid)
    assert (
        row is not None and row.status == "done" and row.extra["grounding_outcome"] == "timed_out"
    )
    assert json.dumps(g)


def test_a_figure_from_a_file_of_the_chat_names_the_file(tmp_path):
    """The person attached the file one message ago: the model still reads it,
    so its figures are not "Unverified" and not "Not from Stonks data"."""
    part = (
        '<attachment trust="untrusted" name="trades.csv">\n'
        "Ticker,Date,Realised P&L\nKO,2026-11-05,-41.70\nAAPL,2026-11-03,184.20\n"
        "</attachment>"
    )
    first = "I have the file."
    second = "You lost 41.70 USD on KO. AAPL lost 184.20 USD."
    model = StreamModel(
        calls=[
            [first, ModelTurn(text=first, finish_reason="stop")],
            [second, ModelTurn(text=second, finish_reason="stop")],
        ]
    )
    read = {"images_for": lambda m: ([part] if m.attachments else [], ())}
    h = harness(tmp_path, model, turn_kw=read)
    cid = h.conversation()

    _turn(h, cid, "here", attachments=["att_1"])
    _turn(h, cid, "How did KO do?")
    figures = {f["text"]: f for f in _grounding(h, cid)[-1]["figures"]}
    ko, aapl = figures["41.70"], figures["184.20"]
    assert ko["status"] == "verified"
    assert (ko["source"]["file"], ko["source"]["ticker"]) == ("trades.csv", "KO")
    assert ko["source"]["toolCallId"] is None
    assert (aapl["status"], aapl["mismatch"]["on"]) == ("unverified", "sign")


class CompareBridge(FakeBridge):
    """Two tickers with no company name in the result."""

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        rows = [
            {"ticker": "AAPL.US", "volatility": 0.244},
            {"ticker": "MSFT.US", "volatility": 0.219},
        ]
        return ToolOutcome(ok=True, content={"series": rows})


def _apple_with_the_volatility_of_microsoft(tmp_path, names_for: Any) -> dict[str, Any]:
    model = StreamModel(
        calls=_tool_then("Apple's volatility is 21.9%.", ToolCall("c1", "get_portfolio", {}))
    )
    h = harness(tmp_path, model, bridge=CompareBridge(), turn_kw={"names_for": names_for})
    cid = h.conversation()
    _turn(h, cid, "How risky is Apple?")
    [g] = _grounding(h, cid)
    assert g["state"] == "checked"
    [figure] = g["figures"]
    return figure


def test_a_company_is_known_by_its_name_when_the_results_only_hold_its_code(tmp_path):
    asked: list[list[str]] = []

    def names_for(tickers: Sequence[str]) -> dict[str, str]:
        asked.append(list(tickers))
        return {"AAPL.US": "Apple Inc", "MSFT.US": "Microsoft Corporation"}

    figure = _apple_with_the_volatility_of_microsoft(tmp_path, names_for)
    assert asked == [["AAPL.US", "MSFT.US"]]
    assert (figure["status"], figure["mismatch"]["on"]) == ("unverified", "ticker")
    assert figure["source"]["ticker"] == "MSFT.US"


def test_a_failing_name_lookup_leaves_the_check_as_it_was(tmp_path):
    def busy(tickers: Sequence[str]) -> dict[str, str]:
        raise RuntimeError("the lake is busy")

    assert _apple_with_the_volatility_of_microsoft(tmp_path, busy)["status"] == "verified"


def test_a_slow_name_lookup_never_holds_the_answer(tmp_path, monkeypatch):
    from stonks.assistant.turn import grounding

    monkeypatch.setattr(grounding, "NAMES_SECONDS", 0.05)
    release = threading.Event()

    def slow(tickers: Sequence[str]) -> dict[str, str]:
        release.wait(20)
        return {"AAPL.US": "Apple Inc"}

    try:
        assert _apple_with_the_volatility_of_microsoft(tmp_path, slow)["status"] == "verified"
        assert not release.is_set()
    finally:
        release.set()
