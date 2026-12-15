"""Grounding of chat answers (CHAT-GRND-1 to CHAT-GRND-12): what the
``stonks.grounding`` event says about each figure, date and data age."""

from __future__ import annotations

from datetime import UTC, date, datetime

from stonks.assistant.chat_grounding import (
    ToolData,
    asked_date,
    build_grounding,
    grounding_metrics,
)

NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)  # a Tuesday, before the US close


def _tool(tool: str, result, call_id: str = "c1", **arguments) -> ToolData:
    return ToolData(call_id, tool, arguments, {"ok": True, "result": result})


def _ground(answer: str, *tools: ToolData, **kw):
    kw.setdefault("now", NOW)
    return build_grounding(answer, list(tools), message_id=7, **kw)


def _status(g, text: str) -> str:
    [f] = [f for f in g["figures"] if f["text"] == text]
    return f["status"]


# ---- CHAT-GRND-1 and 2: figures with sources, the rest unverified --------------------


def test_a_matched_figure_carries_its_source_tool_key_and_as_of():
    bars = _tool(
        "get_bars",
        [{"ticker": "AAPL.US", "timestamp": "2026-12-14", "close": 251.37}],
        ticker="AAPL.US",
    )
    g = _ground("AAPL.US closed at 251.37 and its beta is 1.87.", bars)
    assert g["messageId"] == 7 and g["state"] == "checked"
    [close, beta] = g["figures"]
    assert close["text"] == "251.37" and close["status"] == "verified"
    assert close["occurrence"] == 0
    src = close["source"]
    assert src["toolCallId"] == "c1" and src["key"] == "AAPL.US"
    assert src["tool"] and src["asOf"] == int(datetime(2026, 12, 14, tzinfo=UTC).timestamp() * 1000)
    assert beta == {"text": "1.87", "occurrence": 0, "status": "unverified"}


def test_occurrence_counts_earlier_copies_of_the_same_text():
    g = _ground("1.5 here, 1.5 there", _tool("get_portfolio", {"x": 1.5}))
    assert [f["occurrence"] for f in g["figures"]] == [0, 1]


def test_numbers_in_code_and_link_targets_are_not_figures():
    g = _ground(
        "See `run 4512` and [the job](/jobs?id=8812). Value 42.5.",
        _tool("get_portfolio", {"v": 42.5}),
    )
    assert [f["text"] for f in g["figures"]] == ["42.5"]


def test_free_numbers_are_left_out():
    g = _ground("2 ideas from 2025", _tool("get_portfolio", {}))
    assert g["figures"] == []


def test_mostly_unverified_and_the_turn_metrics():
    g = _ground("1.11, 2.22 and 3.33", _tool("get_portfolio", {"a": 1.11}))
    assert g["mostlyUnverified"] is True
    m = grounding_metrics(g)
    assert m["grounding_outcome"] == "flagged" and round(m["unverified_share"], 2) == 0.67
    ok = _ground("1.11", _tool("get_portfolio", {"a": 1.11}))
    assert grounding_metrics(ok) == {"unverified_share": 0.0, "grounding_outcome": "ok"}


# ---- CHAT-GRND-4 and 5: as-of range and staleness ---------------------------------


def test_the_as_of_range_spans_the_oldest_and_newest_tool_data():
    bars = _tool(
        "get_bars",
        [
            {"timestamp": "2026-12-10", "close": 1.0},
            {"timestamp": "2026-12-14", "close": 2.0},
        ],
        ticker="AAPL.US",
    )
    g = _ground("ok", bars)
    ms = lambda d: int(datetime.fromisoformat(d).replace(tzinfo=UTC).timestamp() * 1000)  # noqa: E731
    assert g["asOf"] == {"oldest": ms("2026-12-10"), "newest": ms("2026-12-14")}
    assert g["stale"] is None


def test_no_dated_data_means_no_as_of_line():
    assert _ground("hello", _tool("list_strategies", [{"id": "s1"}]))["asOf"] is None


def test_prices_older_than_the_last_session_close_are_stale():
    """The Tuesday 15:00 UTC answer has Monday as the last close: Thursday
    data is two sessions old (Fri, Mon)."""
    bars = _tool("get_bars", [{"timestamp": "2026-12-10", "close": 9.5}], ticker="AAPL.US")
    g = _ground("It closed at 9.5.", bars)
    assert g["stale"] == {"kind": "prices", "day": "2026-12-10", "sessions": 2}


def test_history_the_person_asked_for_is_not_stale():
    bars = _tool(
        "get_bars",
        [{"timestamp": "2026-12-10", "close": 9.5}],
        ticker="AAPL.US",
        end="2026-12-10",
    )
    assert _ground("It closed at 9.5.", bars)["stale"] is None


def test_an_old_or_failed_broker_sync_is_stale():
    at = "2026-12-13T09:00:00+00:00"
    book = _tool("get_portfolio", {"cash": 10.5, "last_sync_at": at, "live": True})
    g = _ground("Cash is 10.5.", book)
    assert g["stale"]["kind"] == "broker_sync"
    assert g["stale"]["at"] == int(datetime.fromisoformat(at).timestamp() * 1000)
    fresh = _tool(
        "get_portfolio",
        {"cash": 10.5, "last_sync_at": "2026-12-15T14:00:00+00:00", "last_sync_status": "failed"},
    )
    assert _ground("Cash is 10.5.", fresh)["stale"]["kind"] == "broker_sync"
    ok = _tool("get_portfolio", {"cash": 10.5, "last_sync_at": "2026-12-15T14:00:00+00:00"})
    assert _ground("Cash is 10.5.", ok)["stale"] is None


# ---- CHAT-GRND-6: paper and live never summed --------------------------------------


def test_a_sum_across_paper_and_live_books_is_refused():
    books = _tool(
        "list_portfolios",
        [
            {"id": "pf_a", "live": False, "equity": 1200.5},
            {"id": "pf_b", "live": True, "equity": 300.25},
        ],
    )
    g = _ground("Together 1,500.75, paper 1,200.5.", books)
    assert _status(g, "1,500.75") == "mixed_modes"
    assert _status(g, "1,200.5") == "verified"


def test_a_sum_within_one_mode_is_only_unverified():
    books = _tool(
        "list_portfolios",
        [
            {"id": "a", "live": False, "equity": 1200.5},
            {"id": "b", "live": False, "equity": 300.25},
        ],
    )
    assert _status(_ground("Together 1,500.75.", books), "1,500.75") == "unverified"


# ---- CHAT-GRND-7: counts from cut lists ----------------------------------------------


def test_a_count_of_a_truncated_list_is_unverified():
    rows = [{"ticker": f"T{i}.US", "qty": 1000 + i} for i in range(20)]
    cut = _tool(
        "get_portfolio", {"positions": [*rows, {"truncated": True, "total": 57, "shown": 20}]}
    )
    g = _ground("You hold 20 positions, 57 in all.", cut)
    assert _status(g, "20") == "unverified"
    assert _status(g, "57") == "verified"


def test_a_count_of_a_paged_list_is_unverified():
    page = _tool("list_fills", {"items": [{"qty": 1000 + i} for i in range(12)], "has_more": True})
    assert _status(_ground("12 fills", page), "12") == "unverified"
    full = _tool("list_fills", {"items": [{"qty": 1000 + i} for i in range(12)]})
    assert _status(_ground("12 fills", full), "12") == "verified"


# ---- CHAT-GRND-8: money figures the model made up -----------------------------------


def test_a_money_or_return_figure_no_tool_gave_is_not_from_stonks():
    pf = _tool("get_pnl", {"pnl": 120.0, "cost": 1000.0})
    g = _ground("Your P&L is 120, a return of 12%. Volatility 0.31.", pf)
    assert _status(g, "120") == "verified"
    assert _status(g, "12%") == "not_from_stonks"
    assert _status(g, "0.31") == "unverified"
    g2 = _ground("The position is worth $5,400.", pf)
    assert _status(g2, "$5,400") == "not_from_stonks"


# ---- CHAT-GRND-9: past dates -------------------------------------------------------


def test_asked_date_reads_iso_and_written_dates_before_today():
    today = date(2026, 12, 15)
    assert asked_date("What did I hold on 2025-06-30?", today) == date(2025, 6, 30)
    assert asked_date("my book on 30 June 2025", today) == date(2025, 6, 30)
    assert asked_date("my book on June 30, 2025", today) == date(2025, 6, 30)
    assert asked_date("my book today", today) is None
    assert asked_date("alerts for 2027-01-02", today) is None


def test_a_past_date_answer_says_as_known_on_and_names_tools_without_as_of():
    g = _ground(
        "ok",
        _tool("get_market_breadth", {"up": 10}),
        asked_on=date(2025, 6, 30),
        pit=[
            {"tool": "get_market_breadth", "label": "Market breadth", "asOf": "2025-06-30"},
            {"tool": "search_instruments", "label": "Find instruments", "asOf": None},
        ],
    )
    assert g["asKnownOn"] == "2025-06-30"
    assert {"what": "Find instruments", "reason": "uses today's data"} in g["notChecked"]
    assert all(n["what"] != "Market breadth" for n in g["notChecked"])


# ---- CHAT-GRND-10: dates from model memory ------------------------------------------


def test_dates_no_tool_returned_are_from_model_memory():
    bars = _tool("get_bars", [{"timestamp": "2026-12-14", "close": 2.0}], ticker="X.US")
    g = _ground(
        "The last bar is 2026-12-14 (14 December 2026). The split was on 3 March 2021, "
        "after the 2008 Financial Crisis.",
        bars,
    )
    texts = [m["text"] for m in g["memoryClaims"]]
    assert "3 March 2021" in texts
    assert "2008 Financial Crisis" in texts
    assert "2026-12-14" not in texts and "14 December 2026" not in texts


def test_years_after_the_model_cutoff_are_flagged_unless_a_tool_said_them():
    g = _ground(
        "Earnings in 2026 rose, as in 2024.", _tool("get_pnl", {}), model_cutoff=date(2025, 1, 31)
    )
    assert [m["text"] for m in g["memoryClaims"]] == ["2026"]
    g2 = _ground(
        "Earnings in 2026 rose.",
        _tool("get_pnl", {"year": 2026}),
        model_cutoff=date(2025, 1, 31),
    )
    assert g2["memoryClaims"] == []


def test_the_person_own_dates_are_not_memory():
    g = _ground("On 3 March 2021 you bought it.", _tool("get_pnl", {}), user_texts=["3 March 2021"])
    assert g["memoryClaims"] == []


# ---- CHAT-GRND-12: locale forms in an answer ----------------------------------------


def test_a_german_figure_is_matched_and_marked_as_written():
    g = _ground("Der Wert ist 1.234,56.", _tool("get_portfolio", {"value": 1234.56}))
    assert g["figures"][0]["text"] == "1.234,56"
    assert g["figures"][0]["status"] == "verified"


def test_the_person_own_numbers_are_not_figures_to_check():
    g = _ground(
        "You asked about 250.5, and it is 251.37.",
        _tool("get_bars", {"close": 251.37}),
        user_texts=["is it above 250.5?"],
    )
    assert [f["text"] for f in g["figures"]] == ["251.37"]


def test_a_lone_event_word_is_not_a_named_event():
    g = _ground("Default settings apply. War is not in the data.", _tool("get_pnl", {}))
    assert g["memoryClaims"] == []
