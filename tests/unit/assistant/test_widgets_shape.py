"""Widget shapers (D15, CHAT-GENUI-2, CHAT-GENUI-5, CHAT-STATE-6)."""

from __future__ import annotations

from stonks.assistant import widgets
from stonks.assistant.fake import FakeChatModel, Script, call

from .chat_support import harness, run


def test_shapers_are_discovered_with_fallbacks_last():
    kinds = [m.KIND for m in widgets.shapers()]
    assert set(kinds[:-2]) == {
        "pnl",
        "positions",
        "price_chart",
        "run_card",
        "flow_suggestion",
    }
    assert kinds[-2:] == ["table", "empty"]


def test_bars_become_a_price_chart_with_its_caption():
    result = {
        "ticker": "AAPL.US",
        "bars": [
            {"date": f"2026-01-{d:02d}", "close": 100 + d, "adj_close": 100 + d}
            for d in range(1, 31)
        ],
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
    # CHAT-GENUI-6: the chart page of that instrument (a real console route)
    assert w["openInStonks"] == {"path": "/charts/AAPL.US", "query": {}}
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


def test_no_portfolios_points_to_portfolios():
    w = widgets.shape("list_portfolios", {}, {"items": []}, tool_call_id="c")
    assert w["data"]["thing"] == "portfolios" and w["data"]["link"] == "/portfolios"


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
            tid, _ = h.start(cid, "look at $A")
            await h.runtime.wait(tid)

    run(go)
    wire = h.wire(cid)
    (widget,) = [w["value"] for w in wire if w.get("name") == "stonks.widget"]
    assert widget["kind"] == "price_chart" and widget["toolCallId"] == "b1"
    caller = next(m for m in h.store.all_messages(cid) if m.tool_calls)
    assert caller.meta["widgets"][0]["kind"] == "price_chart"


# ---- the catalog (CHAT-GENUI-2, 6, 7, 12, 13) -------------------------------


def _portfolio(live: bool) -> dict:
    return {
        "mode": "auto" if live else "paper",
        "live": live,
        "portfolio_id": "pf_core",
        "taken_at": "2026-12-04T21:00:00Z",
        "cash": 1000.0,
        "currency": "USD",
        "positions": [
            {
                "ticker": "AAPL.US",
                "quantity": 10,
                "price": 190.5,
                "market_value": 1905.0,
                "weight": 0.66,
                "unrealized_pnl": 105.0,
                "currency": "USD",
            }
        ],
        "total_value": 2905.0,
    }


def test_a_portfolio_is_a_positions_table_stamped_from_its_book():
    w = widgets.shape("get_portfolio", {}, _portfolio(live=True), tool_call_id="p")
    assert w["kind"] == "positions" and w["mode"] == "LIVE"
    assert w["data"]["columns"][0] == "ticker"
    assert w["data"]["rows"][0][:2] == ["AAPL.US", 10]
    assert w["openInStonks"] == {"path": "/insights", "query": {}, "portfolio": "pf_core"}
    paper = widgets.shape("get_portfolio", {}, _portfolio(live=False), tool_call_id="p")
    assert paper["mode"] == "PAPER"
    assert "AAPL.US" in paper["fallbackMarkdown"]


def test_an_empty_portfolio_is_still_a_positions_card_never_blank():
    book = {**_portfolio(live=False), "positions": []}
    w = widgets.shape("get_portfolio", {}, book, tool_call_id="p")
    assert w["kind"] == "positions" and w["data"]["rows"] == []
    assert w["mode"] == "PAPER" and w["fallbackMarkdown"]


def test_pnl_is_a_pnl_card_from_the_tool_figures_only():
    series = {
        "strategy_id": None,
        "live": False,
        "base_currency": "EUR",
        "rows": [
            {"day": "2026-12-03", "total_value": 10000.0, "daily_change": None},
            {"day": "2026-12-04", "total_value": 10250.0, "daily_change": 250.0},
        ],
        "net_flows": 0.0,
        "as_of": "2026-12-04",
        "costs": {"market": 260.0, "fees": 10.0, "financing": 0.0, "slippage": 0.0, "total": 250.0},
    }
    w = widgets.shape("get_pnl", {"portfolio_id": "pf_core"}, series, tool_call_id="q")
    assert w["kind"] == "pnl" and w["mode"] == "PAPER"
    items = {i["label"]: i["value"] for i in w["data"]["items"]}
    assert w["data"]["currency"] == "EUR"
    assert items["Value"] == 10250.0 and items["Day change"] == 250.0
    assert items["Change over the range"] == 250.0 and items["Fees"] == -10.0
    assert w["openInStonks"] == {"path": "/insights", "query": {}, "portfolio": "pf_core"}
    # the headline leaves a deposit out, the row counts it
    headline = {"day": "2026-12-04", "change": -50.0, "change_pct": -0.005, "net_flows": 300.0}
    moved = widgets.shape("get_pnl", {}, {**series, "day_change": headline}, tool_call_id="q")
    assert {i["label"]: i["value"] for i in moved["data"]["items"]}["Day change"] == -50.0
    # a shadow book has no stamp: it is never money
    shadow = widgets.shape("get_pnl", {}, {**series, "live": None}, tool_call_id="q")
    assert "mode" not in shadow


def test_a_book_stamp_comes_from_live_not_from_the_follow_mode():
    """CHAT-GENUI-7: an auto book on paper money is PAPER, a live book is LIVE."""
    rows = [{"ticker": "A", "qty": 1}]
    auto_paper = widgets.shape(
        "list_orders", {}, {"items": rows, "mode": "auto", "live": False}, tool_call_id="c"
    )
    live = widgets.shape(
        "list_orders", {}, {"items": rows, "mode": "approve", "live": True}, tool_call_id="c"
    )
    assert auto_paper["mode"] == "PAPER" and live["mode"] == "LIVE"


def test_every_widget_has_an_open_in_stonks_link():
    """CHAT-GENUI-6: the matching console page, with the same parameters."""
    orders = widgets.shape(
        "list_orders", {"ticker": "AAPL.US"}, {"items": [{"a": 1}]}, tool_call_id="c"
    )
    assert orders["openInStonks"] == {"path": "/orders", "query": {"ticker": "AAPL.US"}}
    fills = widgets.shape("list_fills", {}, {"items": [{"a": 1}]}, tool_call_id="c")
    assert fills["openInStonks"] == {"path": "/orders/fills", "query": {}}
    empty = widgets.shape("get_bars", {"ticker": "X.US"}, {"bars": []}, tool_call_id="c")
    assert empty["openInStonks"] == {"path": "/data", "query": {}}
    other = widgets.shape("some_unknown_tool", {}, {"items": [{"a": 1}]}, tool_call_id="c")
    assert "openInStonks" not in other  # no matching page: no link rather than a wrong one


def _lab_result(verdict: str = "pass") -> dict:
    return {
        "timed_out": False,
        "job": {
            "id": "job_1",
            "kind": "lab_run",
            "status": "succeeded",
            "params": {"strategy": "momentum"},
            "started_at": "2026-12-04T10:00:00Z",
            "finished_at": "2026-12-04T10:05:30Z",
        },
        "result": {
            "class_path": "stonks.strategies.examples.momentum.Momentum",
            "best_score": 1.42,
            "verdict": verdict,
            "run_id": "lr_9",
            "n_trials_run": 40,
            "n_trials_class": 120,
            "survival_reports": [
                {"test_id": "deflated_sharpe", "passed": True, "metrics": {"dsr": 0.97}},
                {"test_id": "pbo", "passed": True, "metrics": {"pbo": 0.12}},
            ],
        },
    }


def test_a_finished_run_card_carries_verdict_dsr_pbo_and_trials():
    """CHAT-GENUI-13: never a bare Sharpe or return."""
    w = widgets.shape("wait_for_job", {"job_id": "job_1"}, _lab_result(), tool_call_id="w", rows=20)
    assert w["kind"] == "run_card"
    d = w["data"]
    assert d["status"] == "succeeded" and d["verdict"] == "passed"
    assert d["deflatedSharpe"] == 0.97 and d["pbo"] == 0.12 and d["trials"] == 40
    assert d["runId"] == "lr_9" and d["bestObjective"] == 1.42 and d["elapsedS"] == 330
    assert w["openInStonks"] == {"path": "/lab/ledger/lr_9", "query": {}}
    assert "Survival tests passed" in w["fallbackMarkdown"] and "40 trials" in w["fallbackMarkdown"]
    failed = widgets.shape("wait_for_job", {}, _lab_result("fail"), tool_call_id="w")
    assert failed["data"]["verdict"] == "failed"


def test_a_running_job_card_carries_progress_for_the_live_card():
    """CHAT-GENUI-12: trials done out of budget, best so far, elapsed and ETA."""
    job = {
        "id": "job_2",
        "kind": "lab_run",
        "status": "running",
        "progress": 0.25,
        "params": {"strategy": "momentum", "n_trials": 40},
        "eta_seconds": 90.0,
    }
    w = widgets.shape("run_lab", {"strategy": "momentum"}, job, tool_call_id="r")
    d = w["data"]
    assert d["status"] == "running" and d["trialsBudget"] == 40 and d["trialsDone"] == 10
    assert d["etaS"] == 90.0 and d["kind"] == "lab_run"
    assert w["openInStonks"] == {"path": "/ops/jobs", "query": {"job": "job_2"}}


def test_a_partial_list_tells_the_model_it_is_partial(tmp_path):
    """CHAT-GENUI-5: the model knows the person sees 20 of 312."""
    model = FakeChatModel(
        turns=[Script(calls=(call("get_portfolio", {}, id="o1"),)), Script(text="ok")]
    )
    h = harness(tmp_path, model)

    async def orders(name, arguments):
        from stonks.assistant.tools import ToolOutcome

        positions = [{"ticker": f"T{i}.US", "quantity": 1} for i in range(312)]
        return ToolOutcome(ok=True, content={"live": False, "cash": 0, "positions": positions})

    h.bridge.call = orders  # type: ignore[method-assign]
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at T0 T1 T2 T3 T4 T5 T6")
            await h.runtime.wait(tid)

    run(go)
    second = model.requests[1][0]
    tool_text = " ".join(str(m.content) for m in second if m.role == "tool")
    assert "20 of 312" in tool_text and "partial" in tool_text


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
