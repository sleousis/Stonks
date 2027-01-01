"""The assistant's tool catalog against the MCP tools (CHAT-MCP-2 to -8):
the schema budget per request, categories derived from annotations and
toolsets, the safe reads they make reachable, the review of every offered
write, the cached tool list and the catalog version."""

from __future__ import annotations

import json
from dataclasses import replace

import anyio
import pytest

from stonks.assistant import catalog, tool_index
from stonks.assistant.model import ModelTurn, ToolCall
from stonks.assistant.tools import McpToolBridge, ToolInfo
from tests.integration.auth.helpers import session_principal

from .chat_support import FakeBridge, StreamModel, harness, run

OBJ = {"type": "object", "properties": {}}


@pytest.fixture(scope="module")
def index() -> tool_index.ToolIndex:
    return tool_index.tool_index()


def _schema_tokens(specs) -> int:
    """About four characters a token: the measure the requirement asks for."""
    text = json.dumps(
        [{"name": s.name, "description": s.description, "parameters": s.parameters} for s in specs]
    )
    return len(text) // 4


# ---- CHAT-MCP-2: about twenty schemas, the rest one step away --------------------------


def test_the_default_request_carries_about_twenty_schemas_and_its_token_cost_is_measured(index):
    by_name = index.by_name()
    default = [by_name[n].spec() for n in sorted(catalog.offered((), order_tools=False))]
    specs = default + list(catalog.meta_specs())
    assert len(specs) <= catalog.DEFAULT_SCHEMA_CAP
    tokens = _schema_tokens(specs)
    # measured 2026-12-15: about 4,100 tokens. The cap leaves some room, not a free pass
    assert 1000 < tokens <= catalog.DEFAULT_SCHEMA_TOKENS


def test_every_category_stays_small():
    for name, (_about, tools) in catalog.categories().items():
        assert len(tools) <= catalog.CATEGORY_MAX_TOOLS, name


def test_many_categories_on_keep_the_newest_inside_the_request_budget():
    every = sorted(catalog.categories())
    names = catalog.offered(every, order_tools=True)
    schemas = len(names) + len(catalog.meta_specs())
    assert schemas <= catalog.MAX_REQUEST_SCHEMAS
    on = catalog.effective_categories(every)
    assert every[-1] in on  # the newest always stays
    assert set(on) < set(every)


def test_the_newest_category_is_kept_even_when_it_alone_is_large():
    assert catalog.effective_categories(["studio", "lab"])[-1] == "lab"
    assert "lab" in catalog.effective_categories(["lab"])


def test_a_set_aside_category_says_how_to_bring_it_back():
    every = sorted(catalog.categories())
    on = catalog.effective_categories(every)
    gone = next(c for c in every if c not in on)
    tool = sorted(catalog.categories()[gone][1])[0]
    why = catalog.why_not_offered(tool, on, order_tools=True)
    assert f"enable_tool_category({gone!r})" in why


class _AlertsBridge(FakeBridge):
    async def tools(self) -> list[ToolInfo]:
        return [*await super().tools(), ToolInfo("list_alerts", "alerts", OBJ, True, False, False)]


def test_a_call_into_a_set_aside_category_brings_it_back_and_runs(tmp_path):
    """The person turned every category on in the sheet (cnv_a556): a tool
    of an older, set-aside category still runs, and its category is newest."""
    call = ToolCall("a1", "list_alerts", {})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")],
            _answer("No alerts."),
        ]
    )
    bridge = _AlertsBridge()
    h = harness(tmp_path, model, bridge=bridge)
    stored = ["alerts", "lab", "studio", "journal"]
    assert "alerts" not in catalog.effective_categories(stored)
    cid = h.conversation(categories=stored)

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "any alerts?")
            await h.runtime.wait(tid)

    run(go)
    assert [n for n, _a in bridge.calls] == ["list_alerts"]
    assert h.store.conversation(cid).tool_categories[-1] == "alerts"


# ---- CHAT-MCP-3: derived from annotations and toolsets ---------------------------------


def _info(name: str, group: str, *, read_only: bool = True, destructive: bool = False):
    return ToolInfo(name, name, OBJ, read_only, destructive, False, group=group)


def test_a_new_read_tool_joins_its_toolsets_category():
    cats = catalog.derive_categories([_info("list_saved_screens_v2", "screener")])
    assert "list_saved_screens_v2" in cats["screener"][1]


def test_a_new_write_or_destructive_tool_is_never_derived():
    cats = catalog.derive_categories(
        [
            _info("make_screen_v2", "screener", read_only=False),
            _info("odd_read", "screener", destructive=True),
            _info("read_live_thing", "live"),  # live is a group the chat never reads
        ]
    )
    derived = set().union(*(t for _a, t in cats.values()))
    assert not {"make_screen_v2", "odd_read", "read_live_thing"} & derived


def test_never_and_kept_out_reads_stay_out_even_with_a_read_hint():
    cats = catalog.derive_categories(
        [_info("place_order", "reads"), _info("list_signups", "reads")]
    )
    derived = set().union(*(t for _a, t in cats.values()))
    assert "place_order" not in derived
    assert "list_signups" not in derived


def test_derived_categories_add_no_write(index):
    by_name = index.by_name()
    curated = set().union(*(t for _a, t in catalog.CATEGORIES.values()))
    derived = set().union(*(t for _a, t in catalog.categories().values())) - curated
    assert derived
    assert [n for n in derived if not by_name[n].read_only or by_name[n].destructive] == []


# ---- CHAT-MCP-4: the safe reads that were never offered --------------------------------


@pytest.mark.parametrize(
    ("tool", "category"),
    [
        ("list_universes", "universes"),
        ("get_universe_members", "universes"),
        ("run_screen", "screener"),
        ("list_screens", "screener"),
        ("list_factors", "factors"),
        ("get_factor_values", "factors"),
        ("get_calendar", "calendars"),
        ("get_news", "calendars"),
        ("get_company_statements", "company"),
        ("get_company_holders", "company"),
        ("get_covered_call_yields", "options"),
        ("get_health_report", "system"),
        ("get_round_trip", "journal"),
        ("get_look_through", "portfolio"),
        ("get_moves_together", "portfolio"),
    ],
)
def test_a_safe_read_is_reachable_through_a_category(tool, category):
    assert tool in catalog.categories()[category][1]
    assert catalog.category_of(tool) == category
    assert catalog.find_tools(tool)["matches"][0]["category"] == category


def test_news_still_withholds_writes_after_it_runs():
    assert catalog.is_external("get_news")


# ---- CHAT-MCP-5: every offered write was reviewed and asks first -----------------------


def test_every_offered_write_is_reviewed_for_admin_reach(index):
    by_name = index.by_name()
    every = catalog.offered(catalog.categories(), order_tools=True, budget=None)
    writes = {n for n in every if not by_name[n].read_only}
    assert writes == set(catalog.REVIEWED_WRITES)
    assert all(len(note) > 20 for note in catalog.REVIEWED_WRITES.values())


def test_reviewed_writes_outside_research_writes_wait_for_a_confirm():
    for name in catalog.REVIEWED_WRITES:
        if name not in catalog.RESEARCH_WRITES:
            assert not catalog.runs_without_asking(name, {}), name


# ---- CHAT-MCP-6: the tool list is cached ------------------------------------------------


def test_the_index_is_built_once_and_shared():
    assert tool_index.tool_index() is tool_index.tool_index()


def test_listing_a_bridges_tools_builds_no_server(monkeypatch):
    from stonks.accounts import Role

    tool_index.tool_index()  # warm, as the app does

    def boom(*_a, **_k):
        raise AssertionError("the tool list was rebuilt")

    monkeypatch.setattr("stonks.mcp.server.build_server", boom)
    monkeypatch.setattr("stonks.mcp.server.build_server_with_groups", boom)

    async def no_app(scope, receive, send):  # pragma: no cover - never reached
        raise AssertionError

    bridge = McpToolBridge(no_app, session_principal("usr_a", Role.TRADER))
    names = {i.name for i in anyio.run(bridge.tools)}
    assert {"get_portfolio", "list_universes"} <= names


def test_a_token_limited_to_some_toolsets_keeps_that_limit(index):
    only = index.for_toolsets(["calendars"])
    assert {i.name for i in only} == {
        i.name for i in index.tools if i.group == "calendars" or i.name == "whoami"
    }


# ---- CHAT-MCP-8: the catalog version follows the tools ---------------------------------


def test_the_version_changes_when_an_annotation_changes_or_a_tool_is_added(index):
    base = list(index.tools)
    v0 = tool_index.catalog_version(base)
    assert tool_index.catalog_version(base) == v0
    flipped = [replace(base[0], read_only=not base[0].read_only), *base[1:]]
    assert tool_index.catalog_version(flipped) != v0
    assert tool_index.catalog_version([*base, _info("new_read", "reads")]) != v0


def test_invalidate_rebuilds_the_cached_list_and_its_version(monkeypatch, index):
    real = tool_index._load
    extra = _info("list_brand_new_things", "screener")

    def with_one_more(max_wait_seconds):
        return [*real(max_wait_seconds), extra]

    monkeypatch.setattr(tool_index, "_load", with_one_more)
    assert tool_index.tool_index() is index  # cached until told
    tool_index.invalidate()
    try:
        fresh = tool_index.tool_index()
        assert fresh.version != index.version
        assert "list_brand_new_things" in catalog.categories()["screener"][1]
    finally:
        monkeypatch.setattr(tool_index, "_load", real)
        tool_index.invalidate()
    assert tool_index.tool_index().version == index.version


# ---- CHAT-MCP-7: search_my_chats --------------------------------------------------------


def _answer(text: str) -> list[object]:
    return [text, ModelTurn(text=text, finish_reason="stop")]


def test_search_my_chats_finds_the_persons_earlier_chats_with_links(tmp_path):
    search = ToolCall("q1", "search_my_chats", {"query": "dividend"})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(search,), finish_reason="tool_calls")],
            _answer("You asked about it before."),
        ]
    )
    h = harness(tmp_path, model)
    earlier = h.conversation()
    h.store.add_message(earlier, "user", "When is the next dividend for AAPL?", parent_id=None)
    other = h.conversation(owner="usr_bob")
    h.store.add_message(other, "user", "My dividend secret plan", parent_id=None)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "what did I ask about dividends?")
            await h.runtime.wait(tid)

    run(go)
    tool_row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    found = json.loads(tool_row.content)
    assert found["ok"] is True
    matches = found["result"]["matches"]
    assert [m["conversation_id"] for m in matches] == [earlier]
    assert matches[0]["link"].startswith(f"/assistant/{earlier}?m=")
    assert "dividend" in matches[0]["snippet"].lower()
    assert "\x02" not in matches[0]["snippet"]


def test_search_my_chats_is_a_meta_tool_that_reads():
    assert "search_my_chats" in catalog.META_TOOLS
    assert any(s.name == "search_my_chats" for s in catalog.meta_specs())
    assert catalog.is_external("search_my_chats")


def test_the_assistant_suggests_and_never_edits_a_strategy():
    """REQ-FLOW-AI-1: a chat finds blocks, reads a draft and suggests. The
    tools that change a draft, and the long forms, stay out."""
    from stonks.assistant import catalog

    offered = catalog.offered(catalog.categories(), order_tools=True, budget=None)
    blocks = {
        "get_block_catalogue",
        "get_flow_schema",
        "check_flow",
        "edit_draft_flow",
        "get_strategy_flow",
        "get_flow_values",
        "estimate_draft_test",
        "quick_test_draft",
        "fetch_flow_value_names",
    }
    assert offered & blocks == set()
    assert offered >= {
        "find_strategy_blocks",
        "propose_flow_edits",
        "get_flow_proposal",
        "get_draft_flow",
    }
