"""A strategy muted for a while (REQ-NOTIF-TG-11).

A mute stops every channel for one person's alerts about one strategy until
it runs out. The inbox still gets each alert, and ``high`` urgency (a halt
or a failure on real money) still goes out, so a mute never hides a problem.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.store.state import SqliteState

#: How long the Telegram button mutes a strategy.
MUTE_FOR = timedelta(days=1)


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


class MuteStore:
    def __init__(self, state: SqliteState) -> None:
        self._state = state

    def mute(self, user_id: str, strategy_id: str, *, until: datetime, now: datetime) -> None:
        """Mute, or move the end of a mute that runs already."""
        with self._state.transaction():
            self._state.execute(
                "DELETE FROM notification_mutes WHERE user_id = ? AND until <= ?",
                [user_id, _iso(now)],
            )
            self._state.execute(
                "INSERT INTO notification_mutes (user_id, strategy_id, until, created_at)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(user_id, strategy_id) DO UPDATE SET"
                " until = excluded.until, created_at = excluded.created_at",
                [user_id, strategy_id, _iso(until), _iso(now)],
            )

    def unmute(self, user_id: str, strategy_id: str) -> None:
        self._state.execute(
            "DELETE FROM notification_mutes WHERE user_id = ? AND strategy_id = ?",
            [user_id, strategy_id],
        )

    def muted_until(
        self, user_id: str, strategy_id: str | None, *, now: datetime
    ) -> datetime | None:
        """When the mute ends, or ``None`` while the strategy is not muted."""
        if strategy_id is None:
            return None
        rows = self._state.sql(
            "SELECT until FROM notification_mutes"
            " WHERE user_id = ? AND strategy_id = ? AND until > ?",
            [user_id, strategy_id, _iso(now)],
        )
        return datetime.fromisoformat(rows[0]["until"]) if rows else None
