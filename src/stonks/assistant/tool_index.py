"""Every MCP tool the assistant knows, built once per process (CHAT-MCP-6)
with a version that follows the tools (CHAT-MCP-8).

Listing the tools used to build the whole MCP server (about two hundred
tools) for every chat turn, every Tools sheet and every skill editor. The
tools only change with the code, so the list is built once, on first use,
and shared. A token limited to some toolsets reads the same list through
:meth:`ToolIndex.for_toolsets`, with the same rule the MCP server uses.

The version is a short hash of each tool's name, toolset, annotations and
schema, plus the assistant's own catalog lists. Adding a tool or changing
its annotations gives a new version. :func:`invalidate` drops the cached
list, so the next read builds it again with its new version.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from stonks.assistant.tools import ToolInfo
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.tool_index")

#: The longest wait a job tool's description names (the bridge's default).
DEFAULT_WAIT_SECONDS = 60.0


@dataclass(frozen=True)
class ToolIndex:
    tools: tuple[ToolInfo, ...]
    version: str
    _by_name: dict[str, ToolInfo] = field(default_factory=dict[str, ToolInfo], compare=False)

    def by_name(self) -> dict[str, ToolInfo]:
        if not self._by_name:
            self._by_name.update({t.name: t for t in self.tools})
        return self._by_name

    def for_toolsets(self, toolsets: Collection[str] | None) -> list[ToolInfo]:
        """The tools a token limited to ``toolsets`` keeps (None: all)."""
        from stonks.mcp.toolsets import allowed

        return [t for t in self.tools if allowed(t.name, t.group, toolsets)]


def _tool_facts(tool: ToolInfo) -> list[object]:
    schema = hashlib.sha256(
        (tool.description + json.dumps(tool.parameters, sort_keys=True, default=str)).encode()
    ).hexdigest()[:16]
    return [tool.name, tool.group, tool.read_only, tool.destructive, tool.takes_confirm, schema]


def catalog_version(tools: Iterable[ToolInfo]) -> str:
    """A short hash of the tools and the assistant's catalog lists."""
    from stonks.assistant import catalog

    facts = {
        "tools": sorted(_tool_facts(t) for t in tools),  # pyright: ignore[reportUnknownArgumentType, reportUnknownLambdaType]
        "catalog": catalog.fingerprint(),
    }
    text = json.dumps(facts, sort_keys=True, default=str)
    return "cat-" + hashlib.sha256(text.encode()).hexdigest()[:12]


def _load(max_wait_seconds: float) -> list[ToolInfo]:
    """Build the MCP server once with a client that is never called and
    read every tool's schema, annotations and toolset."""
    from stonks.mcp.client import ApiClient
    from stonks.mcp.server import build_server_with_groups
    from stonks.mcp.tools.common import ALIASES

    api = ApiClient("http://127.0.0.1", token="assistant-index")
    server, groups = build_server_with_groups(api, max_wait_seconds=max_wait_seconds)
    out: list[ToolInfo] = []
    for tool in server._tool_manager.list_tools():  # pyright: ignore[reportPrivateUsage]
        if tool.name in ALIASES:
            continue
        notes = tool.annotations
        schema = dict(tool.parameters or {"type": "object", "properties": {}})
        out.append(
            ToolInfo(
                name=tool.name,
                description=tool.description or "",
                parameters=schema,
                read_only=bool(notes and notes.read_only_hint),
                destructive=bool(notes and notes.destructive_hint),
                takes_confirm="confirm" in (schema.get("properties") or {}),
                group=groups.get(tool.name),
            )
        )
    return sorted(out, key=lambda t: t.name)


_lock = threading.Lock()
_cache: dict[float, ToolIndex] = {}


def tool_index(max_wait_seconds: float = DEFAULT_WAIT_SECONDS) -> ToolIndex:
    """The shared index, built on first use."""
    found = _cache.get(max_wait_seconds)
    if found is not None:
        return found
    with _lock:
        found = _cache.get(max_wait_seconds)
        if found is None:
            tools = tuple(_load(max_wait_seconds))
            found = ToolIndex(tools, catalog_version(tools))
            _cache[max_wait_seconds] = found
            _log.info("assistant.tool_index_built", tools=len(tools), version=found.version)
        return found


def invalidate() -> None:
    """Drop the cached list: the next read builds it, and its version, again."""
    with _lock:
        _cache.clear()
    from stonks.assistant import catalog

    catalog.invalidate()
