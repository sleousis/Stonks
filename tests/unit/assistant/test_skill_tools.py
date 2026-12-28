"""A picked skill brings the tools it names (CHAT-SKILL-2, CHAT-SKILL-15),
checked against the real MCP tools: a built-in that names a tool nobody has
fails here, and a skill opens nothing the chat itself could not turn on."""

from __future__ import annotations

import re

import pytest

from stonks.assistant import catalog, tool_index
from stonks.assistant.skills import BUILTINS, Skill
from stonks.assistant.widgets import _base as widgets

SKILLS = [pytest.param(s, id=s.name) for s in BUILTINS.values()]
#: Words with underscores in a skill's text are tool names, nothing else.
TOOL_WORD = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")


@pytest.fixture(scope="module")
def index() -> tool_index.ToolIndex:
    return tool_index.tool_index()


def _offer(index: tool_index.ToolIndex, tools, categories=(), **kw) -> set[str]:
    base = {"order_tools": False, "research_only": False}
    return set(catalog.turn_tools(index.by_name(), categories, allowed=tools, **(base | kw)))


# ---- the built-ins ------------------------------------------------------------------


@pytest.mark.parametrize("skill", SKILLS)
def test_every_tool_a_builtin_names_exists(skill: Skill, index):
    in_text = set(TOOL_WORD.findall(skill.body)) - {a.name for a in skill.arguments}
    named = set(skill.allowed_tools or ()) | set(skill.steps) | in_text
    assert named - set(index.by_name()) - set(catalog.META_TOOLS) == set()


@pytest.mark.parametrize("skill", SKILLS)
def test_a_picked_builtin_offers_every_tool_it_names_in_a_new_chat(skill: Skill, index):
    assert skill.allowed_tools, "a built-in names the tools its instructions need"
    assert _offer(index, skill.allowed_tools) == set(skill.allowed_tools)
    in_text = set(TOOL_WORD.findall(skill.body)) - {a.name for a in skill.arguments}
    assert in_text - set(catalog.META_TOOLS) <= set(skill.allowed_tools)


# ---- what a skill can open, and what it cannot ----------------------------------------


def test_a_skill_opens_the_tool_it_names_and_not_the_rest_of_its_category(index):
    assert _offer(index, ("get_portfolio", "get_news")) == {"get_portfolio", "get_news"}


def test_a_skill_never_opens_what_the_chat_itself_cannot_turn_on(index):
    everything = tuple(index.by_name())
    reachable = catalog.offered(catalog.categories(), order_tools=False, budget=None)
    opened = _offer(index, everything)
    assert opened < reachable
    assert not opened & (catalog.NEVER | catalog.ORDER_TOOLS | catalog.KEPT_OUT_READS)


def test_a_tool_that_asks_every_time_needs_its_category_on(index):
    tools = ("engage_kill_switch", "delete_price_alert", "list_halts")
    assert _offer(index, tools) == {"list_halts"}
    assert _offer(index, tools, ["risk", "alerts"]) == set(tools)


def test_research_only_and_outside_text_still_leave_reads_alone(index):
    tools = ("get_news", "create_price_alert", "create_draft")
    assert _offer(index, tools, research_only=True) == {"get_news"}
    assert _offer(index, tools, reads_only=True) == {"get_news"}


def test_a_tool_the_account_does_not_have_stays_out(index):
    limited = {i.name: i for i in index.for_toolsets(["reads"])}
    out = catalog.turn_tools(
        limited, (), order_tools=False, research_only=False, allowed=("get_portfolio", "get_news")
    )
    assert set(out) == {"get_portfolio"}


def test_order_tools_come_only_from_the_admins_setting(index):
    assert _offer(index, ("draft_order",)) == set()
    assert _offer(index, ("draft_order",), order_tools=True) == {"draft_order"}


# ---- words for the model --------------------------------------------------------------


def test_a_loaded_skill_says_where_its_tools_are():
    note = catalog.skill_tools_note(("get_portfolio", "get_news", "get_calendar", "nope"))
    assert "get_portfolio" in note and "nope" not in note
    assert "in calendars: get_calendar, get_news" in note
    assert "enable_tool_category" in note
    assert catalog.skill_tools_note(None) == ""
    assert "enable_tool_category" not in catalog.skill_tools_note(("get_portfolio",))


def test_a_tool_outside_the_picked_skill_is_refused_with_that_reason():
    """Turning its category on would change nothing, so the refusal does not say so."""
    why = catalog.why_not_offered(
        "get_news", ["calendars"], order_tools=False, skill_tools=("get_portfolio",)
    )
    assert "skill" in why and "enable_tool_category" not in why
    named = catalog.why_not_offered(
        "engage_kill_switch", [], order_tools=False, skill_tools=("engage_kill_switch",)
    )
    assert "enable_tool_category('risk')" in named
    unknown = catalog.why_not_offered("nope", [], order_tools=False, skill_tools=("get_bars",))
    assert "not one the assistant can use" in unknown


def test_the_reason_never_points_at_a_category_that_would_not_help():
    """The skill opens create_price_alert by itself, so its category is not why
    it is missing: the chat is research only, or the account lacks the tool."""
    skill = {"order_tools": False, "skill_tools": ("create_price_alert",)}
    research = catalog.why_not_offered(
        "create_price_alert", [], research_only=True, read_only=False, **skill
    )
    assert "research only" in research and "enable_tool_category" not in research
    lacking = catalog.why_not_offered("create_price_alert", [], known=False, **skill)
    assert "not available to your account" in lacking


# ---- other lists of tool names --------------------------------------------------------


def test_every_tool_with_a_page_link_exists(index):
    assert set(widgets.PAGES) - set(index.by_name()) == set()
