"""What the assistant can never do, whatever a chat turns on: every
category on, order tools on. Each claim is checked over the routes behind
the tools it may see, so a tool added to the catalog later is judged too
(REQ-BOOKS-ROLE-5, REQ-STRAT-XA-7, REQ-ADV-XC-12, REQ-DATA-INT-4)."""

from __future__ import annotations

import re

import anyio
import pytest

from stonks.assistant import catalog
from stonks.assistant.tools import McpToolBridge, ToolInfo
from stonks.mcp.tools import MODULES
from stonks.mcp.toolsets import group_name
from tests.integration.app.multiuser.test_mcp_permissions import CASES
from tests.integration.auth.helpers import session_principal

EVERYTHING = catalog.offered(catalog.categories(), order_tools=True, budget=None)
#: Tools whose route only computes or checks, though it is a POST.
COMPUTE = {
    "validate_rule_spec",
    "get_option_payoff",
    "check_factor_expression",
    "get_factor_values",
    "get_factor_value_sources",
    "run_screen",
    "explain_ranking_score",
    "get_ranking_scores",
    "get_moves_together",
}


@pytest.fixture(scope="module")
def bridge() -> McpToolBridge:
    from stonks.accounts import Role

    async def no_app(scope, receive, send):  # pragma: no cover - nothing may reach it
        raise AssertionError("a refused call reached the API")

    return McpToolBridge(no_app, session_principal("usr_a", Role.ADMIN))


@pytest.fixture(scope="module")
def infos(bridge) -> dict[str, ToolInfo]:
    return {i.name: i for i in anyio.run(bridge.tools)}


def _writes() -> dict[str, tuple[str, str]]:
    """The offered tools that change something, and the route each calls."""
    return {
        name: CASES[name].route for name in EVERYTHING - COMPUTE if CASES[name].route[0] != "GET"
    }


def test_every_offered_tool_exists_and_the_write_routes_are_known(infos):
    assert set(infos) >= EVERYTHING
    unmarked = [n for n in EVERYTHING if not infos[n].read_only and n not in _writes()]
    assert unmarked == []
    assert all(infos[n].read_only is False for n in _writes())


@pytest.mark.parametrize(
    "never",
    [
        # books: reviews, notes, flows, tax settings, imports (REQ-BOOKS-ROLE-5)
        r"^/api/(tca|journal|tax|imports|statement-imports|connections)\b",
        r"^/api/portfolios/\{portfolio_id\}",
        # governance (REQ-STRAT-XA-7)
        r"^/api/strategies\b",
        r"^/api/model-versions\b",
        r"^/api/studio/drafts/\{draft_id\}/(register|enable|disable)$",
        # options approval, orders and the engine (REQ-ADV-XC-12)
        r"/live/",
        r"^/api/stream\b",
        r"^/api/orders/(?!drafts$)",
        r"^/api/(tickets|ticks|planner|brokers)\b",
        # data loads (REQ-DATA-INT-4)
        r"^/api/(ingest|universes|backups|schedule|settings|auth)\b",
    ],
)
def test_no_offered_write_reaches(never):
    assert {n: r for n, r in _writes().items() if re.search(never, r[1])} == {}


def test_governance_and_data_loads_are_never_offered_by_name():
    """In NEVER, so adding one to a category by mistake still hides it."""
    assert {
        "promote_strategy",
        "shadow_strategy",
        "retire_strategy",
        "swap_model_version",
        "reject_model_version",
        "retrain_models",
        "register_draft",
        "enable_draft",
        "disable_draft",
        "run_ingest",
        "ensure_universe_data",
        "refresh_universe",
        "import_index_history",
        "sync_connection",
        "sync_all_connections",
        "add_journal_note",
        "edit_journal_note",
        "place_order",
        "confirm_rebalance",
        "set_execution_algo",
    } <= catalog.NEVER


def test_the_books_tools_it_may_use_only_read(infos):
    """Every tool of the books modules: in the catalog means read only."""
    books = {"tca", "journal", "cash_flows", "tax", "insights"}
    assert books <= {group_name(m) for m in MODULES}
    offered = {
        n
        for n in EVERYTHING
        if re.match(r"^/api/(tca|journal|tax|fx|insights)\b|.*/cash-flows$", CASES[n].route[1])
    }
    assert len(offered) >= 8
    assert [n for n in offered if not infos[n].read_only] == []


def test_options_and_engine_status_are_readable(infos):
    """REQ-ADV-XC-12: chains, payoffs and engine status, all read only."""
    reads = {
        "list_option_underlyings",
        "get_option_chain",
        "list_option_structures",
        "get_option_payoff",
        "get_options_live",
        "get_stream_status",
    }
    assert reads <= EVERYTHING
    assert all(infos[n].read_only for n in reads)
    assert all(n in catalog.LABELS for n in reads)


# ---- arguments held back from the chat ------------------------------------------------


@pytest.mark.parametrize("name", ["run_lab", "run_draft_lab"])
def test_a_lab_run_offers_no_way_to_register_or_load_data(infos, name):
    spec = infos[name].spec()
    assert not set(spec.parameters["properties"]) & catalog.HELD_BACK_ARGUMENTS
    assert "web app" in spec.description


@pytest.mark.parametrize("argument", sorted(catalog.HELD_BACK_ARGUMENTS))
def test_a_held_back_argument_is_refused_before_any_request(bridge, argument):
    """A model that sends it anyway gets an answer, and nothing runs."""
    args = {
        "class_path": "x.y:Z",
        "start": "2025-01-01",
        "end": "2025-06-01",
        "universe": ["UP.US"],
        argument: True,
        "confirm": True,
    }
    outcome = anyio.run(bridge.call, "run_lab", args)
    assert outcome.ok is False and argument in outcome.error and "web app" in outcome.error


def test_a_held_back_argument_set_to_false_is_dropped():
    args = {"budget": 5, "register_strategy": False, "ensure_data": None}
    assert catalog.refused_argument(args) is None
    assert catalog.refused_argument({"ensure_data": True}) == "ensure_data"
