"""Grounding of chat answers, part two (CHAT-GRND-15 to CHAT-GRND-20): a
figure the model derived offers "Compute it", data-quality marks, currencies,
the model's training cutoff on backtests and the broker's last sync."""

from __future__ import annotations

from datetime import UTC, date, datetime

from stonks.assistant.chat_grounding import ToolData, build_grounding

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)  # a Tuesday, before the US close


def _tool(tool: str, result, call_id: str = "c1", **arguments) -> ToolData:
    return ToolData(call_id, tool, arguments, {"ok": True, "result": result})


def _ground(answer: str, *tools: ToolData, **kw):
    kw.setdefault("now", NOW)
    return build_grounding(answer, list(tools), message_id=7, **kw)


def _figure(g, text: str) -> dict:
    [f] = [f for f in g["figures"] if f["text"] == text]
    return f


# ---- CHAT-GRND-15: a derived money figure offers "Compute it" ------------------------


def test_a_derived_return_offers_the_compute_tool():
    g = _ground("Its return over the year was 12.4%.", _tool("get_bars", {"close": 100.0}))
    f = _figure(g, "12.4%")
    assert f["status"] == "not_from_stonks"
    assert f["computable"] == {"kind": "return", "args": {"figure": "12.4%"}}


def test_the_compute_kind_follows_the_money_word():
    tools = _tool("get_portfolio", {"cash": 1.0})
    assert _figure(_ground("The profit is $431.20.", tools), "$431.20")["computable"]["kind"] == (
        "pnl"
    )
    sized = _ground("A position size of 37.5 shares.", tools)
    assert _figure(sized, "37.5")["computable"]["kind"] == "position_size"
    worth = _ground("The position is worth 9,876.5.", tools)
    assert _figure(worth, "9,876.5")["computable"]["kind"] == "position_value"


def test_an_unverified_figure_that_is_not_money_offers_nothing():
    f = _figure(_ground("Its beta is 1.87.", _tool("get_bars", {})), "1.87")
    assert f["status"] == "unverified" and "computable" not in f


# ---- CHAT-GRND-17: quarantined bars and preflight gaps ------------------------------


def test_a_figure_of_a_ticker_with_quarantined_bars_is_a_data_quality_issue():
    bars = _tool(
        "get_bars", [{"ticker": "ACME.US", "timestamp": "2026-12-14", "close": 41.25}], "b1"
    )
    held = _tool(
        "list_quarantined_bars",
        {"items": [{"ticker": "ACME.US", "timestamp": "2026-12-10", "reasons": ["price_spike"]}]},
        "q1",
        ticker="ACME.US",
    )
    g = _ground("ACME.US closed at 41.25.", bars, held)
    f = _figure(g, "41.25")
    assert f["status"] == "data_quality"
    assert "price spike" in f["reason"] and "ACME.US" in f["reason"]
    assert f["link"] == "/data?aside=ACME.US"
    assert f["source"]["toolCallId"] == "b1"


def test_other_tickers_keep_their_check_mark():
    bars = _tool(
        "get_bars",
        [
            {"ticker": "ACME.US", "timestamp": "2026-12-14", "close": 41.25},
            {"ticker": "GOOD.US", "timestamp": "2026-12-14", "close": 77.5},
        ],
    )
    held = _tool("list_quarantined_bars", [{"ticker": "ACME.US", "reasons": ["missing_price"]}])
    g = _ground("GOOD.US closed at 77.5.", bars, held)
    assert _figure(g, "77.5")["status"] == "verified"


def test_a_lab_result_whose_preflight_found_a_gap_marks_its_figures():
    lab = _tool(
        "wait_for_job",
        {
            "status": "done",
            "result": {
                "sharpe": 1.42,
                "preflight": {
                    "ok": True,
                    "issues": [
                        {
                            "code": "gaps",
                            "severity": "warning",
                            "message": "ACME.US misses 12 bars",
                            "details": {},
                        }
                    ],
                },
            },
        },
    )
    f = _figure(_ground("The Sharpe ratio was 1.42.", lab), "1.42")
    assert f["status"] == "data_quality"
    assert f["reason"] == "ACME.US misses 12 bars" and f["link"] == "/data"


def test_a_clean_preflight_changes_nothing():
    lab = _tool("wait_for_job", {"sharpe": 1.42, "preflight": {"ok": True, "issues": []}})
    assert _figure(_ground("Sharpe 1.42.", lab), "1.42")["status"] == "verified"


# ---- CHAT-GRND-18: currencies --------------------------------------------------------


def _two_books() -> ToolData:
    return _tool(
        "list_portfolios",
        [
            {"id": "pf_us", "currency": "USD", "equity": 1200.5},
            {"id": "pf_eu", "currency": "EUR", "equity": 300.25},
        ],
    )


def test_a_sum_across_currencies_is_refused():
    g = _ground("Together 1,500.75 in all.", _two_books())
    f = _figure(g, "1,500.75")
    assert f["status"] == "mixed_currency"
    assert f["reason"] == "Not added up: different currencies."


def test_a_figure_labelled_with_the_wrong_currency_is_flagged():
    g = _ground("The EU book holds $300.25 and the US book USD 1,200.5.", _two_books())
    wrong = _figure(g, "$300.25")
    assert wrong["status"] == "mixed_currency" and "EUR" in wrong["reason"]
    assert _figure(g, "1,200.5")["status"] == "verified"


def test_an_unlabelled_money_figure_is_flagged_when_currencies_mix():
    g = _ground(
        "The EU book's equity is 300.25 EUR and the US book's equity is 1,200.5.", _two_books()
    )
    assert _figure(g, "300.25")["status"] == "verified"
    bare = _figure(g, "1,200.5")
    assert bare["status"] == "mixed_currency" and "currency" in bare["reason"].lower()


def test_one_currency_needs_no_label():
    one = _tool("get_portfolio", {"currency": "USD", "equity": 1200.5})
    assert _figure(_ground("Equity is 1,200.5.", one), "1,200.5")["status"] == "verified"


# ---- CHAT-GRND-19: backtests and the model's training cutoff ------------------------


def test_a_backtest_after_the_cutoff_says_so():
    bt = _tool("run_backtest", {"cagr": 0.12}, start="2025-06-01", end="2026-06-01")
    g = _ground("It returned 12%.", bt, model_cutoff=date(2025, 1, 31))
    [note] = g["cutoff"]
    assert note == {
        "tool": note["tool"],
        "start": "2025-06-01",
        "end": "2026-06-01",
        "cutoff": "2025-01-31",
        "after": True,
    }
    assert note["tool"]


def test_a_backtest_that_starts_before_the_cutoff_is_not_clean_evidence():
    bt = _tool(
        "wait_for_job",
        {"kind": "lab", "result": {"start": "2020-01-01", "end": "2026-01-01", "sharpe": 1.1}},
    )
    lab = _tool("run_lab", {"job_id": "j1"}, "c2", start="2020-01-01", end="2026-01-01")
    g = _ground("Sharpe 1.1.", bt, lab, model_cutoff=date(2025, 1, 31))
    assert [n["after"] for n in g["cutoff"]] == [False]


def test_no_cutoff_or_no_backtest_means_no_note():
    bt = _tool("run_backtest", {}, start="2025-06-01", end="2026-06-01")
    assert _ground("Done.", bt)["cutoff"] == []
    bars = _tool("get_bars", {}, start="2025-06-01")
    assert _ground("Done.", bars, model_cutoff=date(2025, 1, 31))["cutoff"] == []


# ---- CHAT-GRND-20: the broker's last sync -------------------------------------------


def _synced(at: str, status: str = "ok") -> ToolData:
    return _tool(
        "get_portfolio",
        {"cash": 10.5, "book": {"last_sync_at": at, "last_sync_status": status, "live": True}},
    )


def test_a_broker_figure_states_its_last_sync():
    at = "2026-12-15T14:00:00+00:00"
    g = _ground("Cash is 10.5.", _synced(at))
    assert g["brokerSync"] == {
        "at": int(datetime.fromisoformat(at).timestamp() * 1000),
        "failed": False,
        "stale": False,
    }
    assert g["stale"] is None


def test_a_sync_before_the_last_session_close_is_stale():
    # Monday 13:00 UTC, before Monday's US close at 21:00 UTC: one session closed since.
    g = _ground("Cash is 10.5.", _synced("2026-12-14T13:00:00+00:00"))
    assert g["brokerSync"]["stale"] is True
    assert g["stale"]["kind"] == "broker_sync"


def test_a_weekend_sync_is_fresh_until_the_next_close():
    # Friday after the close, read on Monday morning: no session closed since.
    monday = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
    g = _ground("Cash is 10.5.", _synced("2026-12-11T22:00:00+00:00"), now=monday)
    assert g["brokerSync"]["stale"] is False and g["stale"] is None


def test_a_failed_sync_is_flagged():
    g = _ground("Cash is 10.5.", _synced("2026-12-15T14:30:00+00:00", "error"))
    assert g["brokerSync"]["failed"] is True and g["brokerSync"]["stale"] is True
    assert g["stale"]["kind"] == "broker_sync"


def test_no_broker_data_means_no_sync_line():
    assert _ground("Cash is 10.5.", _tool("get_portfolio", {"cash": 10.5}))["brokerSync"] is None


def test_a_return_in_percent_needs_no_currency_label():
    books = _tool(
        "list_portfolios",
        [
            {"id": "pf_us", "currency": "USD", "equity": 1200.5, "return_pct": 4.2},
            {"id": "pf_eu", "currency": "EUR", "equity": 300.25},
        ],
    )
    assert _figure(_ground("The US book's return is 4.2%.", books), "4.2%")["status"] == "verified"


def test_a_ticker_or_word_next_to_a_figure_is_not_a_currency_label():
    quote = _tool("get_quote", {"ticker": "SPY.US", "currency": "USD", "close": 450.2, "ytd": 12.5})
    g = _ground("SPY 450.2 at the close, YTD 12.5% so far.", quote)
    assert _figure(g, "450.2")["status"] == "verified"
    assert _figure(g, "12.5%")["status"] == "verified"
