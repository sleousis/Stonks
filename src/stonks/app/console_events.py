"""Console events: what an open console must read again now (REQ-UX-SHELL-15).

A halt raised anywhere (another tab, Telegram, the CLI, a circuit breaker),
a resume, or an approval decided elsewhere must show in every open console
within seconds, without a reload. The stream ``GET /api/console/events``
watches a small *version* per topic and sends an event when one moves:

- ``halts``: risk halts and strategy stops (opened, escalated, resumed,
  cleared);
- ``tickets``: order tickets (written, approved, rejected, sent, settled);
- ``drafts``: order drafts (proposed, approved, rejected, expired);
- ``update``: the "Stonks is updating" banner was shown or went
  (REQ-OPS-CD-30). It lives in the app's memory, not the state database.

The same stream carries ``prices`` events: the live prices that moved on
this person's open pages (:mod:`stonks.app.live_prices`, REQ-LEAD-LIVE-6),
picked for them alone. Any other event names the topic only, never a row:
each console then reads the topic again through its own permissions, so the
stream reveals nothing a person could not read. The versions come from the
state database, so a change made by another process (the CLI, the scheduler,
Telegram) shows as well as one made through this API.

The versions are cheap aggregates (row count, last id, last change time)
read on a short poll off the event loop. A topic whose table does not exist
yet has the empty version.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Literal, get_args

from pydantic import BaseModel, Field

from stonks.app.live_prices import LivePriceView
from stonks.store.state import SqliteState

ConsoleTopic = Literal["halts", "tickets", "drafts", "update"]
TOPICS: tuple[ConsoleTopic, ...] = get_args(ConsoleTopic)

#: One aggregate query per table; a topic's version joins its tables'.
_TOPIC_QUERIES: dict[ConsoleTopic, tuple[tuple[str, str], ...]] = {
    "halts": (
        (
            "risk_halts",
            "SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS last,"
            " COALESCE(MAX(cleared_at), '') AS changed FROM risk_halts",
        ),
        (
            "strategy_stops",
            "SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS last,"
            " COALESCE(MAX(cleared_at), '') AS changed FROM strategy_stops",
        ),
    ),
    "tickets": (
        (
            "order_tickets",
            "SELECT COUNT(*) AS n, '' AS last,"
            " COALESCE(MAX(updated_at), '') AS changed FROM order_tickets",
        ),
    ),
    "drafts": (
        (
            "order_drafts",
            "SELECT COUNT(*) AS n, COALESCE(MAX(expires_at), '') AS last,"
            " COALESCE(MAX(decided_at), '') AS changed FROM order_drafts",
        ),
    ),
}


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


def read_versions(state: SqliteState, *, update: str = "") -> dict[ConsoleTopic, str]:
    """The current version of every topic. ``update`` is the banner's
    version (``DeployService.banner_version``)."""
    tables = {r["name"] for r in state.sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    out: dict[ConsoleTopic, str] = {}
    for topic, queries in _TOPIC_QUERIES.items():
        parts: list[str] = []
        for table, sql in queries:
            if table not in tables:
                parts.append("-")
                continue
            row = state.sql(sql)[0]
            parts.append(f"{row['n']}:{row['last']}:{row['changed']}")
        out[topic] = "|".join(parts)
    out["update"] = update
    return out


class SharedVersions:
    """One read of the versions for every open console. They are the same
    for everyone, so twenty open consoles cost what one does."""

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
