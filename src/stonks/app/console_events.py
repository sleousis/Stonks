"""Console events: what an open console must read again now (REQ-UX-SHELL-15,
REQ-QUAL-LIFT-5).

A halt raised anywhere (another tab, Telegram, the CLI, a circuit breaker),
a resume, an approval decided elsewhere or a follow somebody or something
else changed must show in every open console within seconds, without a
reload. The stream ``GET /api/console/events``
watches a small *version* per topic and sends an event when one moves:

- ``halts``: risk halts and strategy stops (opened, escalated, resumed,
  cleared);
- ``tickets``: order tickets (written, approved, rejected, sent, settled);
- ``drafts``: order drafts (proposed, approved, rejected, expired);
- ``follows``: the signed-in person's own follows (added, switched on or
  off, another mode, paused by a broker fault or an admin) and the status
  of the strategies they follow, or a newer version of one. Another
  person's follows never move it;
- ``update``: the "Stonks is updating" banner was shown or went
  (REQ-OPS-CD-30). It lives in the app's memory, not the state database.

The same stream carries ``prices`` events: the live prices that moved on
this person's open pages (:mod:`stonks.app.live_prices`, REQ-LEAD-LIVE-6),
picked for them alone. Any other event names the topic only, never a row:
each console then reads the topic again through its own permissions, so the
stream reveals nothing a person could not read. The versions come from the
state database, so a change made by another process (the CLI, the scheduler,
Telegram) shows as well as one made through this API.

The versions are cheap aggregates read on a short poll off the event loop.
Stored times have whole seconds, so no topic trusts the newest time alone:
each one also counts its rows per state, and two changes in one second are
two versions. A version is a digest: everyone signed in gets the versions,
and none of them shows a count, a name or a time.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from typing import Literal, get_args

from pydantic import BaseModel, Field

from stonks.app.live_prices import LivePriceView
from stonks.store.state import SqliteState

ConsoleTopic = Literal["halts", "tickets", "drafts", "follows", "update"]
TOPICS: tuple[ConsoleTopic, ...] = get_args(ConsoleTopic)

_HALT_ROWS = (
    "SELECT COUNT(*), COALESCE(MAX(id), 0), COUNT(cleared_at), COALESCE(MAX(cleared_at), '')"
    " FROM {table}"
)

#: The queries behind each topic everyone shares, per table they read.
_TOPIC_QUERIES: dict[ConsoleTopic, tuple[tuple[str, str], ...]] = {
    "halts": (
        ("risk_halts", _HALT_ROWS.format(table="risk_halts")),
        ("strategy_stops", _HALT_ROWS.format(table="strategy_stops")),
    ),
    "tickets": (
        (
            "order_tickets",
            "SELECT status, COUNT(*), MAX(updated_at) FROM order_tickets"
            " GROUP BY status ORDER BY status",
        ),
    ),
    "drafts": (
        (
            "order_drafts",
            "SELECT status, COUNT(*), MAX(expires_at), MAX(decided_at) FROM order_drafts"
            " GROUP BY status ORDER BY status",
        ),
    ),
}

#: One person's follows, as their console shows them. A strategy that is
#: approved or retired changes the follow without touching its row.
_FOLLOWS = (
    "SELECT s.id, s.mode, s.enabled, s.weight, s.portfolio_id, s.paused_reason, s.updated_at,"
    " st.status, (SELECT MAX(v.linked_at || v.newer_id) FROM strategy_newer_versions v"
    "  WHERE v.older_id = s.strategy_id)"
    " FROM subscriptions s LEFT JOIN strategies st ON st.id = s.strategy_id"
    " WHERE s.user_id = ? ORDER BY s.id"
)


class ConsoleEvent(BaseModel):
    """One ``data:`` payload of the console event stream."""

    #: The topic to read again (``change`` events). Null on ``ready``,
    #: ``beat`` and ``end``.
    topic: ConsoleTopic | None = None
    #: The topic's new version, opaque. Null on ``beat`` and ``end``.
    version: str | None = None
    #: Every topic's version (``ready`` only), so a console that reconnects
    #: can tell what moved while it was away.
    versions: dict[str, str] | None = None
    #: The live prices that moved on your open pages (``prices`` only).
    prices: list[LivePriceView] | None = None
    #: The server's clock when the event was sent.
    server_time: datetime
    #: Set on ``end``: ``timeout`` (``api.console_stream_seconds`` elapsed).
    #: The console opens a new stream at once.
    reason: Literal["timeout"] | None = None
    #: How often the server checks for changes, in seconds.
    poll_seconds: float | None = Field(default=None, description="Set on ready.")


def read_versions(
    state: SqliteState, *, update: str = "", user_id: str | None = None
) -> dict[ConsoleTopic, str]:
    """The current version of every topic. ``update`` is the banner's
    version (``DeployService.banner_version``). ``user_id`` is whose follows
    ``follows`` watches: without one it never moves."""
    tables = {r["name"] for r in state.sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    out: dict[ConsoleTopic, str] = {
        topic: _digest(state.sql(sql) if table in tables else () for table, sql in queries)
        for topic, queries in _TOPIC_QUERIES.items()
    }
    out["follows"] = follows_version(state, user_id if "subscriptions" in tables else None)
    out["update"] = update
    return out


def follows_version(state: SqliteState, user_id: str | None) -> str:
    """The version of one person's follows. Without a person it never moves."""
    return _digest([state.sql(_FOLLOWS, [user_id]) if user_id else ()])


def _digest(results: Iterable[Sequence[Sequence[object]]]) -> str:
    """One short value for the rows of a topic's queries."""
    rows = [[tuple(row) for row in result] for result in results]
    return hashlib.sha256(repr(rows).encode()).hexdigest()[:16]


class SharedVersions:
    """One read of the shared topics for every open console, so twenty open
    consoles cost what one does. ``follows`` is each person's own and never
    comes from here: a stream lays :func:`follows_version` over it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._at = 0.0
        self._versions: dict[ConsoleTopic, str] | None = None

    def get(
        self, read: Callable[[], dict[ConsoleTopic, str]], *, max_age: float
    ) -> dict[ConsoleTopic, str]:
        """The versions at most ``max_age`` seconds old, from ``read`` when
        the kept ones are older."""
        with self._lock:
            if self._versions is None or time.monotonic() - self._at >= max_age:
                self._versions = read()
                self._at = time.monotonic()
            return self._versions


def changed_topics(
    before: dict[ConsoleTopic, str], after: dict[ConsoleTopic, str]
) -> list[ConsoleTopic]:
    """The topics whose version moved, in :data:`TOPICS` order."""
    return [t for t in TOPICS if before.get(t) != after.get(t)]
