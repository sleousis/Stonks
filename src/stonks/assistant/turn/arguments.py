"""Reading a tool call's arguments: what they are about and whether they fit."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.assistant import listings
from stonks.assistant.privacy import arguments_hash


def subjects(arguments: Mapping[str, Any]) -> set[str]:
    """What a call is about: its tickers and the ids it names."""
    out = {listing for _argument, _index, listing in listings.named(arguments)}
    for key, value in arguments.items():
        if (key == "id" or key.endswith("_id")) and isinstance(value, str) and value.strip():
            out.add(value.strip().upper())
    return out


def call_key(name: str, arguments: dict[str, Any]) -> str:
    """One call for the loop check: the tool and its arguments."""
    return name + ":" + arguments_hash(arguments)


def schema_problem(schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
    """The first way ``arguments`` break the tool's JSON schema, or None."""
    try:
        import jsonschema
    except ImportError:  # pragma: no cover - jsonschema ships with mcp
        return None
    try:
        jsonschema.validate(arguments, schema)
    except jsonschema.ValidationError as exc:
        where = ".".join(str(p) for p in exc.absolute_path) or "arguments"
        return f"{where}: {exc.message[:160]}"
    except jsonschema.SchemaError:
        return None
    return None


def unknown_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
    """Arguments a write tool does not take, or None. The MCP server drops
    them without a word, so a model that guessed a shape (2026-12-12:
    start_research with budget and strategy_draft_id) would put a confirm
    card in front of the person for a call that cannot do what it says."""
    props = schema.get("properties")
    if not isinstance(props, dict) or not props or schema.get("additionalProperties") is True:
        return None
    unknown = sorted(k for k in arguments if k not in props)
    if not unknown:
        return None
    return f"unknown arguments {', '.join(unknown)}; it takes {', '.join(sorted(props))}"
