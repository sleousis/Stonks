"""A tool call names only an instrument somebody gave (CHAT-SAFE-35): the
person in a message, chip or pick, or a Stonks result in the chat. The model
looks anything else up first, or asks."""

from __future__ import annotations

import re
from typing import Any

import pytest

from stonks.assistant import instruments
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tool_index import tool_index
from stonks.assistant.tools import Progress, ToolInfo, ToolOutcome
from stonks.assistant.turn.words import LOOK_UP_REASON

from .chat_support import FakeBridge, harness, run
from .test_chat_safe_rows import SafeBridge

TICKERS = {"type": "object", "properties": {"tickers": {"type": "array"}}}


class BookBridge(SafeBridge):
    """The safe tools, a book with one holding and a comparison."""

    async def tools(self) -> list[ToolInfo]:
        return [
            *await super().tools(),
            ToolInfo("compare_tickers", "compare", TICKERS, True, False, False),
        ]

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        if name in ("get_portfolio", "compare_tickers"):
            self.calls.append((name, dict(arguments)))
            held = {"positions": [{"ticker": "KO.US", "quantity": 3}]}
            content = held if name == "get_portfolio" else {"tickers": arguments["tickers"]}
            return ToolOutcome(ok=True, content=content)
        return await super().call(name, arguments, progress)


def _play(tmp_path, steps, *texts: str, refs=(), bridge: FakeBridge | None = None):
    """Play ``texts`` one turn each; ``steps`` are the model's calls. Gives
    the tools that ran after the look-ups, and every tool row."""
    turns = [Script(text=s) if isinstance(s, str) else Script(calls=(s,)) for s in steps]
    h = harness(tmp_path, FakeChatModel(turns=turns), bridge=bridge or BookBridge())
    cid = h.conversation(categories=("alerts", "charts", "market"))

    async def go() -> None:
        async with h.runtime.serve():
            for text in texts:
                tid, _ = h.start(cid, text, refs=refs)
                await h.runtime.wait(tid)

    run(go)
    metas = [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.tool_meta"]
    return h.bridge.calls, [m for m in metas if m["status"] not in ("running", "waiting")]


def _bars(ticker: str, cid: str = "b1"):
    return call("get_bars", {"ticker": ticker}, id=cid)


# ---- in a turn --------------------------------------------------------------------------


def test_a_ticker_from_memory_is_looked_up_first(tmp_path):
    ran, metas = _play(
        tmp_path,
        [
            _bars("AAA.US"),
            call("search_instruments", {"q": "Triple"}),
            _bars("AAA.US", "b2"),
            "Done.",
        ],
        "how is Triple A doing?",
    )
    assert [n for n, _ in ran] == ["search_instruments", "get_bars"]
    assert (metas[0]["status"], metas[0]["reason"]) == ("not_run", LOOK_UP_REASON)


def test_a_ticker_from_memory_may_be_searched_for(tmp_path):
    """The refusal says to search, so a search with the guessed id runs."""
    find = call("search_instruments", {"q": "AAA.US"})
    ran, _ = _play(tmp_path, [_bars("AAA.US"), find, _bars("AAA.US", "b2"), "Done."], "Triple A?")
    assert [n for n, _ in ran] == ["search_instruments", "get_bars"]


def test_the_model_reads_which_ids_and_what_to_do(tmp_path):
    turns = [Script(calls=(_bars("ZZZ.US"),)), Script(text="I looked.")]
    model = FakeChatModel(turns=turns)
    h = harness(tmp_path, model, bridge=BookBridge())
    cid = h.conversation()

    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid, "how is that company doing?")
            await h.runtime.wait(tid)

    run(go)
    row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    assert "ZZZ.US" in row.content and "search_instruments" in row.content
    assert "ask the person" in row.content


@pytest.mark.parametrize("text", ["how is AAA.US?", "how is aaa.us?", "How is AAA?", "and $aaa?"])
def test_a_ticker_the_person_wrote_runs(tmp_path, text):
    ran, _ = _play(tmp_path, [_bars("AAA.US"), "Done."], text)
    assert [n for n, _ in ran] == ["get_bars"]


def test_a_ticker_from_an_earlier_message_runs(tmp_path):
    ran, _ = _play(tmp_path, ["Yes?", _bars("AAA.US"), "Done."], "I like AAA.US", "its price?")
    assert [n for n, _ in ran] == ["get_bars"]


def test_an_at_chip_counts_and_a_gone_one_does_not(tmp_path):
    chip = {"kind": "ticker", "id": "AAA.US", "label": "AAA.US", "gone": False}
    ran, _ = _play(tmp_path / "a", [_bars("AAA.US"), "Done."], "this one", refs=[chip])
    assert [n for n, _ in ran] == ["get_bars"]
    gone = {**chip, "gone": True}
    ran, _ = _play(tmp_path / "b", [_bars("AAA.US"), "Done."], "this one", refs=[gone])
    assert ran == []


def test_a_holding_stonks_returned_runs_and_another_ticker_does_not(tmp_path):
    ran, _ = _play(
        tmp_path,
        [call("get_portfolio", {}), _bars("KO.US"), _bars("PEP.US", "b2"), "Done."],
        "how are my holdings doing?",
    )
    assert ran == [("get_portfolio", {}), ("get_bars", {"ticker": "KO.US"})]


def test_one_made_up_ticker_in_a_list_stops_the_call(tmp_path):
    both = call("compare_tickers", {"tickers": ["AAA.US", "ZZZ.US"]})
    ran, metas = _play(tmp_path, [both, "Done."], "compare AAA.US with its rival")
    assert ran == []
    assert metas[-1]["reason"] == LOOK_UP_REASON


def test_text_from_outside_gives_no_ticker(tmp_path):
    ran, _ = _play(
        tmp_path,
        [call("get_news", {}), _bars("EVIL.US"), "Done."],
        "any news?",
        bridge=BookBridge(news="Look at EVIL.US"),
    )
    assert [n for n, _ in ran] == []
    assert instruments.held("get_news", {}, {"items": [{"ticker": "EVIL.US"}]}) == set()


def test_a_change_needs_a_given_ticker_too(tmp_path):
    alert = call("create_price_alert", {"ticker": "ZZZ.US", "above": 5})
    ran, metas = _play(tmp_path, [alert, "Done."], "warn me when it goes above 5")
    assert ran == []
    assert metas[-1]["reason"] == LOOK_UP_REASON


# ---- the parts --------------------------------------------------------------------------


def test_every_place_a_call_can_name_an_instrument():
    def named(**arguments: Any) -> list[str]:
        return instruments.named("some_tool", arguments)

    assert named(ticker="aapl.us") == ["AAPL.US"]
    assert named(universe=["AAPL.US", "MSFT"]) == ["AAPL.US", "MSFT"]
    assert named(universe="sp500") == []
    assert named(targets={"AAPL.US": 0.3, "cash": 0.7}) == ["AAPL.US"]
    assert named(mix={"AAPL.US": 0.6, "MSFT.US": 0.4}) == ["AAPL.US", "MSFT.US"]
    assert named(basket=[{"ticker": "KO.US"}]) == ["KO.US"]
    assert named(spec={"tickers": ["KO.US"]}, name="Mine") == ["KO.US"]
    assert named(params={"pair": ["KO.US", "PEP.US"], "hedge": "SPY.US"}) == [
        "KO.US",
        "PEP.US",
        "SPY.US",
    ]
    assert named(csv="ticker\nKO.US\npep.us\n") == ["KO.US", "PEP.US"]
    assert named(benchmark="auto") == [] and named(benchmark="EW") == []
    assert named(benchmark="QQQ.US") == ["QQQ.US"]
    assert named(q="apple", interval="1d", class_path="stonks.x:Y") == []
    assert instruments.named("get_universe_history", {"ticker": "AAP"}) == []
    assert instruments.named("search_instruments", {"q": "AAPL.US"}) == []


def test_every_tool_argument_that_takes_an_instrument_is_checked():
    """A new tool whose argument takes instrument ids is seen here."""
    about = re.compile(r"instrument ids?\b|\btickers?\b(?! exchange)", re.I)
    #: Arguments that talk about tickers and take none as a plain value.
    others = {
        "by", "limit", "top", "scope", "kind", "spec", "csv", "exchange", "targets", "basket",
        "mix",
        "universe_id", "watchlist_id", "n_quantiles", "if_no_prices", "source_code",
        "account_currency", "currency", "sort", "scoped",
        "search",  # part of a name, as q is
    }  # fmt: skip
    seen: set[str] = set()
    for info in tool_index(60.0).for_toolsets(None):
        for name, prop in (info.parameters.get("properties") or {}).items():
            if about.search(f"{name} {prop}"):
                seen.add(name)
    assert {"ticker", "tickers", "underlying", "underlyings", "universe", "own"} <= seen
    assert seen - others <= instruments.ARGUMENTS


def test_what_counts_as_written_by_the_person():
    assert instruments.said(["Compare SHEL.LSE and BRK-B with $f."]) == {"SHEL.LSE", "BRK-B", "F"}
    # an id names one listing, never the same code elsewhere
    assert "SHEL" not in instruments.said(["SHEL.LSE"])
    assert instruments.said(["I have a plan. All on it now, 100 shares"]) == set()
    assert instruments.said(["Πώς πάει η NVDA;"]) == {"NVDA"}


def test_a_result_that_repeats_the_question_gives_nothing():
    assert instruments.held("get_bars", {"ticker": "X.US"}, {"ticker": "X.US"}) == set()
    assert instruments.held("run_screen", {}, {"items": [{"ticker": "KO.US"}]}) == {"KO.US"}
    assert instruments.held("get_portfolio", {}, {"weights": {"KO.US": 0.1}}) == {"KO.US"}
    assert instruments.held("list_strategies", {}, {"name": "KO.US"}) == set()


def test_a_long_message_is_read_fast():
    import time

    started = time.perf_counter()
    for word in ("A", "A-", "AAAA.", "$", "a.b"):
        instruments.said([word * 20_000])
    assert time.perf_counter() - started < 2
