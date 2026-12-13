"""One inventory of everything a person or an agent can call, with the
permission it needs (REQ-API-OPS-4): REST routes, MCP tools, CLI commands.

    uv run python -m stonks.inventory           # a Markdown table
    uv run python -m stonks.inventory --json    # the same as JSON

It is built from the code each time, so it is never stale:

- a route states the permission it declares (``x-permission``), ``sign-in``
  when any signed-in person may call it, or ``none`` when it is public;
- a tool states the routes it calls (:mod:`stonks.mcp.tool_routes`) and the
  permissions of those routes, because the API checks them;
- a command runs in the server's shell, which is admin.

:func:`build_inventory` fails when a tool calls a path that is not a route.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

Kind = Literal["route", "tool", "command"]

#: The permission of every ``stonks`` command: access to the server's shell.
SHELL_PERMISSION = "shell (admin)"

_PARAM = re.compile(r"\{[^{}]*\}")


class UnknownRouteError(LookupError):
    """An inventory entry calls a path the API does not serve."""


@dataclass(frozen=True)
class Entry:
    kind: Kind
    #: ``GET /api/orders``, ``list_orders`` or ``stonks orders list``.
    name: str
    #: Every permission the entry needs, in the order it meets them.
    permissions: tuple[str, ...]
    #: The routes a tool calls; empty for routes and commands.
    routes: tuple[str, ...] = ()


def route_entries(spec: Mapping[str, Any]) -> list[Entry]:
    """Every operation in the OpenAPI contract."""
    from stonks.api.docs import auth_label

    return [
        Entry("route", f"{method.upper()} {path}", (auth_label(method, op, dict(spec)).strip("`"),))
        for path, item in sorted(spec["paths"].items())
        for method, op in sorted(item.items())
        if isinstance(op, dict) and "responses" in op
    ]


def tool_entries(
    calls: Mapping[str, Sequence[tuple[str, str]]], routes: Sequence[Entry]
) -> list[Entry]:
    """Every MCP tool with the routes it calls and their permissions."""
    by_shape: dict[str, Entry] = {}
    for route in routes:
        by_shape[_PARAM.sub("{}", route.name)] = route
    out = []
    for name, made in sorted(calls.items()):
        if not made:
            raise UnknownRouteError(f"tool {name} calls no route")
        hit = []
        for method, path in made:
            route = by_shape.get(f"{method} {path}")
            if route is None:
                raise UnknownRouteError(f"tool {name} calls {method} {path}, which is not a route")
            hit.append(route)
        permissions = dict.fromkeys(p for route in hit for p in route.permissions)
        out.append(Entry("tool", name, tuple(permissions), tuple(r.name for r in hit)))
    return out


def command_entries() -> list[Entry]:
    """Every ``stonks`` command, subcommands included."""
    import typer.main

    from stonks.cli import app

    root = typer.main.get_command(app)
    return [Entry("command", name, (SHELL_PERMISSION,)) for name in _commands(root, "stonks")]


def _commands(command: Any, name: str) -> Iterator[str]:
    children = getattr(command, "commands", None)
    if children is None:
        yield name
        return
    for child, sub in sorted(children.items()):
        yield from _commands(sub, f"{name} {child}")


def build_inventory() -> list[Entry]:
    """Routes, then tools, then commands, each sorted by name."""
    from stonks.api.openapi import render_openapi
    from stonks.mcp.tool_routes import tool_route_calls

    routes = route_entries(json.loads(render_openapi()))
    return [*routes, *tool_entries(tool_route_calls(), routes), *command_entries()]


def render_markdown(entries: Sequence[Entry]) -> str:
    lines = ["| Kind | Name | Permission | Routes |", "|------|------|------------|--------|"]
    lines += [
        f"| {e.kind} | `{e.name}` | {', '.join(e.permissions)} | {', '.join(e.routes)} |"
        for e in entries
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    entries = build_inventory()
    as_json = "--json" in args
    text = json.dumps([asdict(e) for e in entries], indent=2) + "\n" if as_json else ""
    sys.stdout.write(text or render_markdown(entries))


if __name__ == "__main__":
    main()
