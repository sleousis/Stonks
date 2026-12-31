"""Whose live prices these are (owner decision LEAD7).

The vendor's live prices come through the install's data key. Until the
vendor has agreed in writing that others may see them, they are for the
holder of that key only: the person who runs the install, which is its
first active admin. REQ-LEAD-LIVE-9 adds the recorded agreement and live
prices from a person's own broker login.

Everything that uses a live price for a person asks :func:`may_use_live`.
"""

from __future__ import annotations

from stonks.store.state import SqliteState


def key_holder(state: SqliteState) -> str | None:
    """The id of the person who holds the install's data key, ``None``
    before the first admin exists."""
    rows = state.sql(
        "SELECT id FROM users WHERE kind = 'human' AND status = 'active' AND role = 'admin'"
        " ORDER BY created_at, id LIMIT 1"
    )
    return str(rows[0]["id"]) if rows else None


def may_use_live(state: SqliteState, user_id: str | None) -> bool:
    """Whether live prices may be shown to, or used for, this person."""
    return user_id is not None and user_id == key_holder(state)
