"""The language a person reads Stonks in, from their account."""

from __future__ import annotations

from stonks.i18n import SOURCE
from stonks.store.state import SqliteState


def reader_language(state: SqliteState, user_id: str) -> str | None:
    """The console language ``user_id`` picked, or ``None`` for English and
    for a person who picked none: the server cannot see their browser."""
    rows = state.sql("SELECT language FROM users WHERE id = ?", [user_id])
    language = rows[0]["language"] if rows else None
    return None if language in (None, SOURCE) else str(language)
