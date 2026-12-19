"""Which chips in a chat point at something that no longer exists (CHAT-LIST-11).

A chip names a portfolio, strategy, universe, lab run, watchlist, screen or
another chat by id. The thing can be deleted or archived after the message
was sent. Reading the chat marks such a chip ``gone``, so the console says
"No longer exists" instead of linking to a page that fails.

Every kind is looked up on its own and a lookup that fails leaves its chips as
they were: reading a chat never fails because of a chip. Kinds with no owner
record here (tickers, factors) are never marked.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

from stonks.logging import get_logger

_log = get_logger("stonks.app.assistant_refs")

#: kind -> (SQL that returns the ids still there, whether it takes the owner id)
#: The ids are bound as one JSON array, so a long list is still one parameter.
_STATE_LOOKUPS: dict[str, tuple[str, bool]] = {
    "portfolio": (
        "SELECT id FROM portfolios WHERE owner_id = ? AND status != 'archived'"
        " AND id IN (SELECT value FROM json_each(?))",
        True,
    ),
    "strategy": ("SELECT id FROM strategies WHERE id IN (SELECT value FROM json_each(?))", False),
    "lab_run": ("SELECT id FROM lab_runs WHERE id IN (SELECT value FROM json_each(?))", False),
    "run": ("SELECT id FROM lab_runs WHERE id IN (SELECT value FROM json_each(?))", False),
    "watchlist": (
        "SELECT id FROM watchlists WHERE owner_id = ? AND id IN (SELECT value FROM json_each(?))",
        True,
    ),
    "screen": (
        "SELECT id FROM screens WHERE owner_id = ? AND id IN (SELECT value FROM json_each(?))",
        True,
    ),
    "chat": (
        "SELECT id FROM assistant_conversations WHERE owner_id = ? AND deleted_at IS NULL"
        " AND id IN (SELECT value FROM json_each(?))",
        True,
    ),
}

#: Kinds whose chips can be checked here.
CHECKED_KINDS: frozenset[str] = frozenset({*_STATE_LOOKUPS, "universe"})


def gone_refs(
    state_open: Callable[[], Any],
    lake_open: Callable[[], Any] | None,
    owner_id: str,
    refs: Iterable[tuple[str, str]],
) -> set[tuple[str, str]]:
    """The ``(kind, id)`` pairs among ``refs`` whose thing is deleted or
    archived. A kind that cannot be read now is left out (never marked)."""
    wanted: dict[str, set[str]] = {}
    for kind, ref_id in refs:
        if kind in CHECKED_KINDS and ref_id:
            wanted.setdefault(kind, set()).add(ref_id)
    gone: set[tuple[str, str]] = set()
    for kind, ids in wanted.items():
        try:
            if kind == "universe":
                if lake_open is None:
                    continue
                from stonks.universes.store import UniverseStore

                with lake_open() as lake:
                    store = UniverseStore(lake)
                    present = {i for i in ids if store.exists(i)}
            else:
                sql, owned = _STATE_LOOKUPS[kind]
                args: list[Any] = [owner_id] if owned else []
                args.append(json.dumps(sorted(ids)))
                with state_open() as state:
                    present = {str(r[0]) for r in state.sql(sql, args)}
        except Exception as exc:  # one kind failing never fails the chat
            _log.warning("assistant_refs.lookup_failed", kind=kind, error=str(exc))
            continue
        gone.update((kind, i) for i in ids - present)
    return gone


def mark_gone(refs: list[dict[str, Any]], gone: set[tuple[str, str]]) -> list[dict[str, Any]]:
    """``refs`` with ``gone`` set on each chip in ``gone`` (a new list)."""
    return [
        {**r, "gone": True} if (str(r.get("kind", "")), str(r.get("id", ""))) in gone else r
        for r in refs
    ]
