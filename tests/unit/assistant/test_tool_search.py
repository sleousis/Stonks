"""find_tools ranks by any matching word (CHAT-TOOL-34): the words a person
uses find a tool even when only one of them is in its name, label or
description, and the best match comes first."""

from __future__ import annotations

import pytest

from stonks.assistant import catalog
from stonks.assistant.tool_search import ToolText, rank


def _found(query: str) -> list[str]:
    return [m["tool"] for m in catalog.find_tools(query)["matches"]]


@pytest.mark.parametrize(
    ("query", "tool"),
    [
        ("fees", "get_tca_summary"),
        ("dividend", "get_calendar"),
        ("dividends", "get_calendar"),
        ("when is the next earnings date", "get_calendar"),
        ("news", "get_news"),
        ("latest headlines and news for my shares", "get_news"),
        ("tax report", "get_tax_year"),
        ("deposits", "list_cash_flows"),
        ("currency rate", "get_fx_rate"),
        ("sweep the parameters", "run_sweep"),
        ("sector exposure", "get_look_through"),
        ("stop all trading", "engage_kill_switch"),
        ("is stonks healthy", "get_health_report"),
    ],
)
def test_the_words_a_person_uses_find_the_tool(query, tool):
    assert tool in _found(query)[:5]


def test_a_word_that_matches_nothing_does_not_hide_the_others():
    assert "get_news" in _found("news zzzz")
    assert _found("zzzz") == []


def test_no_match_says_what_to_try_next():
    """Names and labels are English, so words in another language find nothing."""
    for query in ("zzzz", "προμήθειες"):
        hint = catalog.find_tools(query)["hint"]
        assert "list_tool_categories" in hint and "English" in hint


def test_a_tools_own_name_returns_that_tool_alone():
    assert _found("get_news") == ["get_news"]


@pytest.mark.parametrize(
    ("query", "tool"),
    [
        ("get_portfolio", "get_portfolio"),
        ("my positions", "get_portfolio"),
        ("profit and loss", "get_pnl"),
        ("my orders", "list_orders"),
    ],
)
def test_a_tool_every_chat_starts_with_is_found_too(query, tool):
    """Left out, "my positions" led to the options tools instead."""
    found = catalog.find_tools(query, [], offered_now=(tool,))
    hit = next(m for m in found["matches"][:3] if m["tool"] == tool)
    assert hit["category"] is None and hit["category_on"] is True and hit["offered"] is True
    assert "from the start" in found["hint"]


def test_the_list_stays_short_enough_for_a_small_model():
    assert 0 < len(_found("read the list of trade strategy market prices")) <= catalog.MAX_FOUND


def test_asking_for_something_only_a_person_does_says_so():
    found = catalog.find_tools("place an order")
    assert "web app" in found["hint"]
    assert "place_order" not in [m["tool"] for m in found["matches"]]


def test_a_word_in_the_description_of_a_tool_nobody_is_offered_gives_no_such_hint():
    assert "never offered" not in catalog.find_tools("delisted")["hint"]


def test_a_picked_skill_that_leaves_every_match_out_is_named():
    found = catalog.find_tools("news", offered_now=(), skill_tools=("get_portfolio",))
    assert "skill" in found["hint"]
    named = catalog.find_tools("news", offered_now=("get_news",), skill_tools=("get_news",))
    assert "skill" not in named["hint"]


# ---- the ranking itself ----------------------------------------------------------------

TOOLS = [
    ToolText("get_fee_table", "Read the fee table", "Every charge."),
    ToolText("get_costs", "Read trade costs", "Commission and fees of each order."),
    ToolText("list_prices", "List prices", "Prices of each share."),
    ToolText("list_things", "List your things", "Anything else."),
]


def test_a_name_beats_a_label_beats_a_description():
    assert rank("fees", TOOLS) == ["get_fee_table", "get_costs"]


def test_a_tool_that_matches_more_of_the_words_ranks_higher():
    assert rank("fees of an order", TOOLS) == ["get_costs", "get_fee_table"]


def test_a_rare_word_counts_more_than_a_common_one():
    tools = [ToolText(n, "") for n in ("get_trade_a", "get_trade_b", "get_trade_c", "get_borrow")]
    assert rank("trade borrow", tools)[0] == "get_borrow"


def test_a_tie_goes_to_the_name_with_the_fewest_other_words():
    """ "my orders" is a wish to read them, not to cancel one."""
    tools = [
        ToolText("cancel_order", "Cancel an order"),
        ToolText("get_order_tca", "Read the costs of an order"),
        ToolText("list_orders", "Read your orders"),
    ]
    assert rank("my orders", tools)[0] == "list_orders"
    assert rank("cancel my order", tools)[0] == "cancel_order"


def test_small_words_never_match_on_their_own():
    assert rank("what are the of", TOOLS) == []
    assert rank("", TOOLS) == []


@pytest.mark.parametrize("query", ["price", "prices", "PRICES", "pric"])
def test_plurals_case_and_the_start_of_a_word_match(query):
    assert rank(query, TOOLS)[0] == "list_prices"
