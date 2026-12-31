"""When was an account last used? One answer for the People page
(REQ-ACCT-ID-13) and for the retention job that closes dormant accounts
(REQ-QUAL-OPEN-23), which only differ in how long is too long."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from stonks.accounts.models import User
from stonks.store.state import SqliteState


def newest_token_use(state: SqliteState) -> dict[str, str]:
    """User id to the last time any of the person's API tokens was used."""
    return {
        r["user_id"]: r["used"]
        for r in state.sql(
            "SELECT user_id, MAX(last_used_at) AS used FROM api_tokens"
            " WHERE last_used_at IS NOT NULL GROUP BY user_id"
        )
    }


def last_seen(user: User, token_use: Mapping[str, str]) -> datetime:
    """The newest of the last sign-in, the last token use and the day the
    account was made."""
    stamps = (user.last_login_at, token_use.get(user.id), user.created_at)
    seen = [datetime.fromisoformat(t) for t in stamps if t]
    return max(t if t.tzinfo else t.replace(tzinfo=UTC) for t in seen)


def is_dormant(user: User, token_use: Mapping[str, str], cutoff: datetime) -> bool:
    """Not seen since ``cutoff``. A disabled or deleted account does not
    count: that person cannot sign in to show they are still there."""
    if user.status != "active" or user.deleted:
        return False
    return last_seen(user, token_use) < cutoff
