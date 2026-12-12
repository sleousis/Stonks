"""Unbacked claims of action (2026-12-12, cnv_a556): the patterns and the
turn's successful tools decide, never the wording of a tool result."""

from __future__ import annotations

import pytest

from stonks.assistant import catalog
from stonks.assistant.honesty import ACTION_NOTE, PROMISE_NOTE, note_for, unbacked_claim

#: The live answer, word for word in the parts that matter.
LIVE = (
    "I have created a new draft called `investments_swing_optimized` (ID: `draft_cdd5859278e7`).\n\n"
    "This draft uses a defined universe of major tech and blue-chip stocks.\n\n"
    "I am now starting a research session to optimize the parameters of this new draft. "
    "This will run a series of trials to find the best configuration.\n\n"
    "I will notify you once the research session is complete."
)


def test_the_live_answer_is_caught_although_the_draft_was_real():
    claim = unbacked_claim(LIVE, ok_tools={"create_draft"}, writes={"create_draft"})
    assert claim is not None and "research session" in claim.sentence
    assert not claim.promise and note_for(claim) == ACTION_NOTE


def test_a_job_tool_backs_the_research_claim_but_not_the_promise():
    claim = unbacked_claim(
        LIVE, ok_tools={"create_draft", "start_research"}, writes={"create_draft"}
    )
    assert claim is not None and claim.promise and note_for(claim) == PROMISE_NOTE


@pytest.mark.parametrize(
    "text",
    [
        "I will create this draft now.",
        "The backtest is now running.",
        "I have started a lab run of the draft.",
        "I've queued a sweep over the lookback.",
        "I'll let you know when the backtest finishes.",
    ],
)
def test_claims_with_nothing_behind_them(text):
    assert unbacked_claim(text, ok_tools={"get_strategy"}) is not None


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("I apologize, I haven't actually started the research session yet.", set()),
        ("Would you like me to start a research session?", set()),
        ("Shall I run a backtest of the draft over two years.", set()),
        ("I ran a search for S&P 500 instruments and found 12.", {"search_instruments"}),
        ("I started a backtest of the draft.", {"run_draft_backtest"}),
        ("I have created the draft `x`.", {"create_draft"}),
        ("I have set up a plan with three steps.", set()),
        ("You will be notified when AAPL crosses 200.", {"create_price_alert"}),
        ("The draft you created earlier uses a 20 day breakout.", set()),
        ("Shadow strategies are watched on a virtual book.", set()),
        ("Here is how the strategy works: it buys breakouts.", set()),
        ("I will explain each strategy in plain language.", set()),
        ("```\nI have started the job\n```", set()),
    ],
)
def test_no_claim_or_a_backed_one(text, ok):
    assert unbacked_claim(text, ok_tools=ok, writes=ok) is None


def test_an_unknown_kind_of_claim_needs_some_successful_write():
    text = "I have saved your watchlist."
    assert unbacked_claim(text, ok_tools={"get_watchlist"}) is not None
    assert unbacked_claim(text, ok_tools={"add_to_watchlist"}, writes={"add_to_watchlist"}) is None


# ---- find_tools and the refusal (catalog) --------------------------------------------


def test_find_tools_finds_a_tool_by_its_own_name():
    """The live query was the tool's name; underscores matched nothing."""
    found = catalog.find_tools("start_research")
    assert [m["tool"] for m in found["matches"]] == ["start_research"]
    assert found["matches"][0]["category"] == "lab"


def test_find_tools_says_whether_the_category_is_on_and_the_tool_offered():
    found = catalog.find_tools("start_research", ["studio"], offered_now={"create_draft"})
    hit = found["matches"][0]
    assert hit["category_on"] is False and hit["offered"] is False
    on = catalog.find_tools("start research", ["lab"], offered_now={"start_research"})
    assert on["matches"][0]["category_on"] is True and on["matches"][0]["offered"] is True


def test_find_tools_names_why_a_never_tool_is_missing():
    found = catalog.find_tools("place_order")
    assert found["matches"] == [] and "web app" in found["hint"]


def test_why_not_offered_names_the_category_to_turn_on():
    why = catalog.why_not_offered("start_research", ["studio"], order_tools=False)
    assert "lab category" in why and "enable_tool_category('lab')" in why


def test_why_not_offered_when_the_category_is_on_but_the_account_lacks_it():
    why = catalog.why_not_offered("start_research", ["lab"], order_tools=False, known=False)
    assert "not available to your account" in why


def test_why_not_offered_for_order_tools_and_research_only():
    assert "order tools" in catalog.why_not_offered("draft_order", [], order_tools=False)
    why = catalog.why_not_offered(
        "run_lab", ["lab"], order_tools=False, research_only=True, read_only=False
    )
    assert "research only" in why


def test_a_class_strategy_result_carries_the_tuning_hint():
    swing = {
        "id": "investments_swing_e9cb9b9c",
        "class_path": "stonks.strategies.examples.investments_swing:InvestmentsSwing",
    }
    hint = catalog.result_hint("get_strategy", swing)
    assert hint is not None and "run_lab" in hint and "run_sweep" in hint
    assert swing["class_path"] in hint
    rule = {"class_path": catalog.RULE_CLASS_PATH}
    assert catalog.result_hint("get_strategy", rule) is None
    assert catalog.result_hint("list_strategies", swing) is None
