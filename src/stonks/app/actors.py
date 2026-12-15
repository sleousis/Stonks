"""The names behind audit actors (REQ-UX-AUDIT-1): ``user:<id>`` is a person,
anything else (``service:system``, ``cli``) has no name here."""

from __future__ import annotations

from collections.abc import Iterable

from stonks.store.state import SqliteState

_PERSON = "user:"


def actor_names(state: SqliteState, actors: Iterable[str]) -> dict[str, str]:
    """``{actor: display name}`` for every actor that is a known person."""
    ids = sorted({a.removeprefix(_PERSON) for a in actors if a.startswith(_PERSON)})
    if not ids:
        return {}
    rows = state.sql(
        f"SELECT id, display_name FROM users WHERE id IN ({','.join('?' * len(ids))})", ids
    )
    return {f"{_PERSON}{r['id']}": str(r["display_name"]) for r in rows}
