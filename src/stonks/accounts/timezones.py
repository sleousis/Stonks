"""A person's time zone: an IANA name on ``users.timezone`` (REQ-ACCT-ID-9,
REQ-QUAL-I18N-3).

The console sends the browser's zone at sign-up, or at the first sign-in of
an account that has none yet, and the profile changes it. Quiet hours, daily
summaries, the assistant and every time Stonks writes in a message read it.
``UTC`` until a zone is set.
"""

from __future__ import annotations

from stonks.core.zones import DEFAULT_ZONE
from stonks.store.state import SqliteState


def user_zone_name(state: SqliteState, user_id: str) -> str:
    """The person's zone, ``UTC`` when none is set."""
    rows = state.sql("SELECT timezone FROM users WHERE id = ?", [user_id])
    return (rows[0]["timezone"] if rows else None) or DEFAULT_ZONE


def owner_zone_name(state: SqliteState, portfolio_id: str) -> str:
    """The zone of the person who owns the portfolio."""
    rows = state.sql(
        "SELECT u.timezone FROM portfolios p JOIN users u ON u.id = p.owner_id WHERE p.id = ?",
        [portfolio_id],
    )
    return (rows[0]["timezone"] if rows else None) or DEFAULT_ZONE
