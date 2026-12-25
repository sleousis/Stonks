"""Lay catalog overrides over a ``Settings`` object with full validation.

Each override rebuilds only its top-level section (``production``,
``notify``, ``scheduler``) through that section's own pydantic model, then
swaps it in with ``model_copy``. The base object is never mutated, and the
other sections are shared as they are.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

from stonks.config_overrides.catalog import find_setting


class NotEditable(KeyError):
    """The key is not in the catalog (a secret, a path, or unknown)."""


def _navigate(node: Any, part: str) -> Any:
    if isinstance(node, list):
        for item in node:
            name = item.get("name") if isinstance(item, dict) else getattr(item, "name", None)
            if name == part:
                return item
        raise NotEditable(part)
    if isinstance(node, dict):
        if part not in node:
            raise NotEditable(part)
        return node[part]
    if isinstance(node, BaseModel):
        if part not in type(node).model_fields:
            raise NotEditable(part)
        return getattr(node, part)
    raise NotEditable(part)


def read_value(settings: Any, key: str) -> Any:
    """The current value of ``key`` in ``settings`` (JSON-ready)."""
    node: Any = settings
    for part in key.split("."):
        node = _navigate(node, part)
    if isinstance(node, BaseModel):
        return node.model_dump(mode="json")
    if isinstance(node, tuple):
        return [list(v) if isinstance(v, tuple) else v for v in node]
    if hasattr(node, "isoformat"):
        return node.isoformat(timespec="minutes") if "time" in type(node).__name__ else str(node)
    return node


def apply_override(settings: Any, key: str, value: Any) -> Any:
    """``settings`` with ``key`` set to ``value``. :class:`NotEditable` for a
    key outside the catalog; ``ValueError`` (pydantic's ``ValidationError``)
    for a bad value or one this machine refuses."""
    entry = find_setting(settings, key)
    if entry is None:
        raise NotEditable(key)
    section, *path = key.split(".")
    current = getattr(settings, section)
    # Secrets never go through validation again: a section may refuse them
    # in its input (``api.token`` comes from the environment only), and no
    # secret is editable. They are put back as they were.
    secrets = _secret_fields(current)
    data = current.model_dump(exclude=set(secrets))
    node: Any = data
    for part in path[:-1]:
        node = _navigate(node, part)
    if not isinstance(node, dict) or path[-1] not in node:
        raise NotEditable(key)
    node[path[-1]] = value
    rebuilt = type(current).model_validate(data)
    if secrets:
        rebuilt = rebuilt.model_copy(update=secrets)
    out = settings.model_copy(update={section: rebuilt})
    if entry.refuses and (why := entry.refuses(read_value(out, key))):
        raise ValueError(why)
    return out


def _secret_fields(section: BaseModel) -> dict[str, Any]:
    """The section's top-level secret fields and their current values."""
    return {
        name: getattr(section, name)
        for name, field in type(section).model_fields.items()
        if "SecretStr" in str(field.annotation)
    }


def apply_overrides(settings: Any, overrides: Mapping[str, Any]) -> tuple[Any, dict[str, str]]:
    """``settings`` with every override that still validates, and the ones
    skipped with why (a stored override a newer release no longer takes)."""
    out = settings
    problems: dict[str, str] = {}
    for key in sorted(overrides):
        try:
            out = apply_override(out, key, overrides[key])
        except (NotEditable, ValueError) as exc:  # pydantic's ValidationError is a ValueError
            problems[key] = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    return out, problems


def with_overrides(settings: Any) -> Any:
    """``settings`` with the overrides stored in its state DB (for entry
    points that load settings once: the CLI and the scheduler process)."""
    from stonks.config_overrides.store import load_override_values
    from stonks.engine.stored_books import with_stored_books

    values = load_override_values(settings.state.path)
    out = apply_overrides(settings, values)[0] if values else settings
    # the intraday portfolios people set up in the console, like the
    # overrides, are part of the settings every entry point reads
    return with_stored_books(with_stored_gateways(out))


def with_stored_gateways(settings: Any) -> Any:
    """``settings`` with the IBKR gateways people took for their own login
    (REQ-EXEC-CONN-10). Like an override they live in the state DB."""
    from stonks.connections.gateway_claims import settings_with_claims

    return settings_with_claims(settings)
