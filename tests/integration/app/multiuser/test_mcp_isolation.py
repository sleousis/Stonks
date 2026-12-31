"""MCP per user (roadmap S10): tenant isolation, end to end.

Alice's MCP server, handed Bob's ids, never shows Bob's rows, and a token
acts as its owner. One case per tool, like the parity sweep in
test_mcp_permissions.py, whose workspace, bridge, servers and tool table
this module reuses. The workspace is built once per module, so this module
pays its own seeding once per worker; being a separate module lets CI put
the two per-tool sweeps in different shards.
"""

from __future__ import annotations

import json
import re

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError

from tests.integration.app.isolation import changes, rows_naming
from tests.integration.app.multiuser import test_mcp_permissions as parity

CASES, TOOLS, _call = parity.CASES, parity.TOOLS, parity._call

# The parity module's fixtures, so this module builds the same workspace.
anyio_backend = parity.anyio_backend
_clean_fakes = parity._clean_fakes
workspace = parity.workspace
seeded = parity.seeded
people = parity.people
app = parity.app
bridge = parity.bridge
tc = parity.tc
servers = parity.servers


#: Who calls and whose rows they aim at: two traders an admin made, and two
#: strangers who signed themselves up (REQ-ACCT-REG-17).
PAIRS = [("alice", "bob"), ("sam", "sue")]


@pytest.mark.anyio
@pytest.mark.parametrize(("caller", "victim"), PAIRS, ids=["admin_created", "self_registered"])
@pytest.mark.parametrize("name", TOOLS)
async def test_mcp_tools_never_show_or_change_another_users_rows(
    name, caller, victim, settings, tc, bridge, servers, people, seeded
):
    """The caller's MCP server, given the victim's ids everywhere (writes
    confirmed), shows none of the victim's rows and changes none of them
    (REQ-QUAL-TEST-8)."""
    case = CASES[name]
    other = people[victim]
    other_ids = other.ids | {"tick": seeded["tick_id"]}
    tag = victim.upper()
    markers = [
        f"{tag}BOOK",
        f"{tag}DRAFT",
        f"{tag}JOB",
        f"{tag}LIST",
        f"{tag}SCREEN",
        f"{tag}PLAN",
        f"{tag}-secret",
        *other.ids.values(),
    ]
    before = rows_naming(settings.state.path, [*markers, other.user_id])
    args = case.args(other_ids)
    result, _ = await _call(servers, bridge, caller, name, args)
    text = " ".join(c.text for c in result.content if hasattr(c, "text"))
    sent = " ".join(str(v) for v in args.values())
    for marker in markers:
        if marker in sent:
            continue  # an error may echo the id the caller sent
        assert marker not in text, (name, marker)
    if any(v in sent for v in other.ids.values()) and case.route[0] == "GET":
        assert result.is_error and "not found" in text.lower(), (name, text)
    # The victim's rows are untouched and still theirs.
    after = rows_naming(settings.state.path, [*markers, other.user_id])
    assert changes(before, after) == [], name
    result, _ = await _call(servers, bridge, victim, "get_draft", {"draft_id": other.ids["draft"]})
    assert not result.is_error


@pytest.mark.anyio
@pytest.mark.parametrize("caller", ["alice", "ada"])
async def test_portfolio_resources_show_only_the_callers_books(caller, tc, servers, people):
    """REQ-API-MCP-17: every book of the caller's, and nobody else's."""
    other = people["bob"].ids["portfolio"]
    async with Client(servers[caller]) as client:
        read = await client.read_resource("stonks://portfolios")
        items = json.loads(read.contents[0].text)["items"]
        assert items and other not in [i["portfolio_id"] for i in items]
        for item in items:
            one = json.loads((await client.read_resource(item["uri"])).contents[0].text)
            assert one["trading"] == item["trading"]
        with pytest.raises(MCPError, match=r"(?i)not found"):
            await client.read_resource(f"stonks://portfolios/{other}/summary")


@pytest.mark.anyio
async def test_tokens_act_as_their_owner(tc, bridge, servers, people):
    alice, bob = people["alice"], people["bob"]
    for who in ("alice", "ada"):
        result, _ = await _call(
            servers, bridge, who, "get_insights", {"portfolio_id": bob.ids["portfolio"]}
        )
        assert result.is_error and "not found" in result.content[0].text.lower()
    # Tokens act as their owner: whoami names the right person.
    result, _ = await _call(servers, bridge, "alice", "whoami", {})
    assert result.structured_content["user_id"] == alice.user_id
    assert re.fullmatch(r"usr_\w+", alice.user_id)


@pytest.mark.anyio
async def test_mcp_tools_never_open_another_persons_private_universe(tc, bridge, servers, people):
    """A universe Bob keeps private answers Alice's tools like a missing one
    (REQ-UNIV-OPEN-5), and never shows in her lists."""
    spec = {"universe_id": "bob_private", "kind": "list", "spec": {"tickers": ["UP.US"]}}
    made, _ = await _call(
        servers, bridge, "bob", "create_universe", spec | {"name": "BOBUNIVERSE", "confirm": True}
    )
    assert not made.is_error, made.content
    named = {"universe_id": "bob_private"}
    window = {"start": "2026-01-05", "end": "2026-03-31"}
    for name, args in (
        ("get_universe", named),
        ("get_universe_members", named),
        ("get_universe_history", named),
        ("get_universe_coverage", named),
        ("refresh_universe", named | {"confirm": True}),
        ("get_factor_values", named | {"factor": "KMID", "as_of": "2026-03-31"}),
        ("run_factor_tearsheet", named | {"factor": "KMID"} | window),
        ("run_factor_bench", named | {"factors": "KMID"} | window),
        ("run_rank_test", named | {"factor": "KMID"} | window),
        ("run_backtest", named | {"strategy_id": "bah_active"} | window),
        ("run_screen", {"spec": named}),
    ):
        result, _ = await _call(servers, bridge, "alice", name, args)
        text = " ".join(c.text for c in result.content if hasattr(c, "text"))
        assert result.is_error and "no universe" in text, (name, text)
        assert "BOBUNIVERSE" not in text and "UP.US" not in text, (name, text)
    listed, _ = await _call(servers, bridge, "alice", "list_universes", {})
    assert "bob_private" not in " ".join(c.text for c in listed.content if hasattr(c, "text"))
