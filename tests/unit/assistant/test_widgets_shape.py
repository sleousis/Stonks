"""Widget shapers (D15, CHAT-GENUI-2, CHAT-GENUI-5, CHAT-STATE-6)."""

from __future__ import annotations

from stonks.assistant import widgets
from stonks.assistant.fake import FakeChatModel, Script, call

from .chat_support import harness, run


def test_shapers_are_discovered_with_fallbacks_last():
    kinds = [m.KIND for m in widgets.shapers()]
    assert kinds[:2] == ["price_chart", "run_card"] and kinds[-2:] == ["table", "empty"]


def test_bars_become_a_price_chart_with_its_caption():
    result = {
        "ticker": "AAPL.US",
        "bars": [{"date": f"2026-01-{d:02d}", "close": 100 + d} for d in range(1, 31)],
    }
    w = widgets.shape(
        "get_bars", {"ticker": "AAPL.US", "interval": "1d"}, result, tool_call_id="c", rows=5
    )
    assert w["kind"] == "price_chart" and w["version"] == 1
    assert len(w["data"]["points"]) == 30 and w["data"]["points"][-1] == {
        "t": "2026-01-30",
        "close": 130,
    }
    assert w["caption"] == {"adjusted": True, "interval": "1d"}
    assert w["openInStonks"]["query"]["ticker"] == "AAPL.US"
    assert "130" in w["fallbackMarkdown"]


def test_a_long_list_is_a_partial_table():
    items = [{"ticker": f"T{i}", "qty": i, "nested": {"x": 1}} for i in range(50)]
    w = widgets.shape(
        "list_orders", {}, {"items": items, "mode": "paper"}, tool_call_id="c", rows=20
    )
    assert w["kind"] == "table" and (w["totalRows"], w["shownRows"]) == (50, 20)
    assert w["data"]["columns"] == ["ticker", "qty"] and w["data"]["numeric"] == [1]
    assert w["mode"] == "PAPER"


def test_an_empty_result_says_why_and_what_next():
    w = widgets.shape("get_bars", {"ticker": "XYZ.US"}, {"bars": []}, tool_call_id="c")
    assert w["kind"] == "empty"
    assert w["data"] == {
        "thing": "bars",
        "subject": "XYZ.US",
        "nextStep": "Fetch prices for it in Data.",
        "link": "/data",
    }


def test_an_empty_list_without_a_search_gives_no_search_advice():
    """CHAT-STATE-6: "Try a wider range or another name" fits a search, not a plain list."""
    w = widgets.shape("list_watchlists", {}, {"items": []}, tool_call_id="c")
    assert w["kind"] == "empty"
    assert w["data"]["nextStep"] == "Nothing here yet."
    searched = widgets.shape("search_instruments", {"q": "zzz"}, {"items": []}, tool_call_id="c")
    assert searched["data"]["nextStep"] == "Try a wider range or another name."


def test_no_portfolios_points_to_portfolio():
    w = widgets.shape("list_portfolios", {}, {"items": []}, tool_call_id="c")
    assert w["data"]["thing"] == "portfolios" and w["data"]["link"] == "/portfolio"


def test_odd_results_get_no_widget_and_never_raise():
    assert widgets.shape("get_portfolio", {}, {"cash": 5}, tool_call_id="c") is None
    # bars with no time column are no chart: the table fallback shows them
    assert (
        widgets.shape("get_bars", {}, {"bars": [{"close": "x"}]}, tool_call_id="c")["kind"]
        == "table"
    )
    assert widgets.shape("run_lab", {}, "started", tool_call_id="c") is None


def test_the_turn_emits_the_widget_and_keeps_it(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_bars", {"ticker": "A"}, id="b1"),)), Script(text="ok")]
    )
    h = harness(tmp_path, model)

    async def bars(name, arguments):
        from stonks.assistant.tools import ToolOutcome

        return ToolOutcome(ok=True, content={"bars": [{"date": "2026-01-01", "close": 1.0}]})

    h.bridge.call = bars  # type: ignore[method-assign]
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)

    run(go)
    wire = h.wire(cid)
    (widget,) = [w["value"] for w in wire if w.get("name") == "stonks.widget"]
    assert widget["kind"] == "price_chart" and widget["toolCallId"] == "b1"
    caller = next(m for m in h.store.all_messages(cid) if m.tool_calls)
    assert caller.meta["widgets"][0]["kind"] == "price_chart"


def test_backtest_and_forecast_results_carry_their_label():
    """CHAT-GRND-11: a backtest widget says "backtest, not a promise" and a
    forecast widget "model forecast", whatever shaper drew it."""
    runs = [{"id": f"r{i}", "sharpe": 1.0 + i / 10} for i in range(3)]
    for tool in ("list_draft_backtests", "list_ledger_runs", "run_options_backtest"):
        w = widgets.shape(tool, {}, {"items": runs}, tool_call_id="c", rows=5)
        assert w is not None and w["caption"]["label"] == "backtest", tool
    fc = [{"date": "2027-01-04", "value": 1.2}, {"date": "2027-01-05", "value": 1.3}]
    w = widgets.shape("get_vol_forecast", {}, {"rows": fc}, tool_call_id="c", rows=5)
    assert w is not None and w["caption"]["label"] == "model_forecast"
    w = widgets.shape("get_insights", {}, {"forecast": True, "rows": fc}, tool_call_id="c", rows=5)
    assert w is not None and w["caption"]["label"] == "model_forecast"
    plain = widgets.shape("list_fills", {}, {"items": runs}, tool_call_id="c", rows=5)
    assert plain is not None and "caption" not in plain
