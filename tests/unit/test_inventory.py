"""The inventory of routes, tools and commands (``stonks.inventory``,
REQ-API-OPS-4): everything callable is listed with its permission, and an
entry that calls a path the API does not serve fails."""

from __future__ import annotations

import inspect
import io
import json
from collections import Counter
from functools import cache
from types import ModuleType, SimpleNamespace

import pytest

from stonks import inventory
from stonks.inventory import Entry, UnknownRouteError, build_inventory, tool_entries
from stonks.mcp import tool_routes
from stonks.mcp.docs import collect_reference
from stonks.mcp.tool_routes import tool_route_calls


@cache
def _entries() -> tuple[Entry, ...]:
    return tuple(build_inventory())


def _named(kind: str) -> dict[str, Entry]:
    return {e.name: e for e in _entries() if e.kind == kind}


def test_every_entry_states_a_permission_and_is_listed_once():
    assert [e for e in _entries() if not e.permissions or not all(e.permissions)] == []
    names = [(e.kind, e.name) for e in _entries()]
    assert len(names) == len(set(names))


def test_routes_state_the_permission_they_declare():
    routes = _named("route")
    assert routes["POST /api/ticks"].permissions == ("operations.run",)
    assert routes["POST /api/auth/login"].permissions == ("auth.sign_in",)


def test_the_tools_are_exactly_the_ones_the_server_registers():
    assert set(_named("tool")) == {t["name"] for t in collect_reference()["tools"]}


def test_a_tool_needs_the_permissions_of_every_route_it_calls():
    tools, routes = _named("tool"), _named("route")
    tick = tools["run_tick"]
    assert "POST /api/ticks" in tick.routes and "operations.run" in tick.permissions
    # A path built by a helper, a table of paths and an old tool name.
    assert "POST /api/studio/drafts/{draft_id}/validate" in tools["validate_draft"].routes
    assert "GET /api/lab/runs/{job_id}/result" in tools["wait_for_job"].routes
    assert tools["live_risk"].routes == tools["get_live_risk"].routes
    for tool in tools.values():
        assert set(tool.permissions) == {p for r in tool.routes for p in routes[r].permissions}


def test_commands_are_listed_with_their_groups_and_run_as_the_shell():
    commands = _named("command")
    assert {"stonks tick", "stonks db init", "stonks ingest backfill run"} <= set(commands)
    assert {e.permissions for e in commands.values()} == {(inventory.SHELL_PERMISSION,)}


def test_a_tool_that_calls_a_path_with_no_route_fails():
    routes = [Entry("route", "GET /api/orders/{order_id}", ("data.read",))]
    assert tool_entries({"one": [("GET", "/api/orders/{}")]}, routes)[0].routes == (
        "GET /api/orders/{order_id}",
    )
    with pytest.raises(UnknownRouteError, match=r"gone calls GET /api/gone"):
        tool_entries({"gone": [("GET", "/api/gone")]}, routes)
    with pytest.raises(UnknownRouteError, match="idle calls no route"):
        tool_entries({"idle": []}, routes)


def test_a_path_the_reader_cannot_follow_fails_instead_of_being_left_out(tmp_path, monkeypatch):
    source = (
        "def register(t, server):\n"
        "    @server.tool()\n"
        "    async def odd(where):\n"
        "        return await t.get(where)\n"
    )
    (tmp_path / "odd_tools.py").write_text(source, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    import odd_tools  # type: ignore[import-not-found]

    assert isinstance(odd_tools, ModuleType)
    with pytest.raises(ValueError, match="cannot read which route odd_tools:4 calls"):
        tool_route_calls([odd_tools])


def test_one_scan_parses_each_tool_module_once(monkeypatch):
    # The first chat message after a start waits for this scan. Parsing a
    # helper's module again for every tool that calls it took over two seconds.
    parsed: Counter[str] = Counter()
    read = inspect.getsource

    def counted(module: ModuleType) -> str:
        parsed[module.__name__] += 1
        return read(module)

    monkeypatch.setattr(
        tool_routes, "inspect", SimpleNamespace(getsource=counted, getmodule=inspect.getmodule)
    )
    assert tool_route_calls()
    assert parsed and set(parsed.values()) == {1}


def test_it_prints_as_a_table_and_as_json(monkeypatch):
    # The module's own stdout, not capsys: the process's stdout also takes the
    # log lines of threads an earlier test left behind, and one slow query
    # there broke the JSON.
    out = io.StringIO()
    monkeypatch.setattr(inventory, "sys", SimpleNamespace(stdout=out, argv=["inventory"]))
    inventory.main(["--json"])
    data = json.loads(out.getvalue())
    assert len(data) == len(_entries())
    text = inventory.render_markdown(_entries())
    assert "| command | `stonks tick` | shell (admin) |  |" in text
