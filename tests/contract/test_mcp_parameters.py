"""Every MCP tool parameter says what it is (REQ-API-MCP-26).

A model picks a tool's arguments from the parameter descriptions alone, so a
bare ``status: string`` is a guess. The tools come from the server itself: a
new tool or parameter is checked by being registered.
"""

from __future__ import annotations

from typing import Any, cast

from stonks.mcp.client import ApiClient
from stonks.mcp.server import build_server


class _NoApi:
    """Listing the tools calls no route."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"listing the tools called the API ({name})")


def _parameters() -> dict[tuple[str, str], dict[str, Any]]:
    server = build_server(cast(ApiClient, _NoApi()))
    return {
        (tool.name, name): schema
        for tool in server._tool_manager.list_tools()
        for name, schema in (tool.parameters.get("properties") or {}).items()
    }


def _plain(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def test_every_tool_parameter_has_a_description():
    parameters = _parameters()
    assert parameters
    bare = sorted(
        f"{tool}.{name}"
        for (tool, name), schema in parameters.items()
        if not str(schema.get("description") or "").strip()
    )
    assert not bare, (
        "these parameters have no description. Add Field(description=...) or one of the "
        "shared types in stonks/mcp/tools/common.py: " + ", ".join(bare)
    )


def test_a_description_says_more_than_the_name():
    echoes = sorted(
        f"{tool}.{name}"
        for (tool, name), schema in _parameters().items()
        if _plain(str(schema.get("description") or "")) == _plain(name)
    )
    assert not echoes
