"""How fresh a broker connection is, in one word (REQ-EXEC-CONN-12).

``never_synced``, ``syncing``, ``synced``, ``stale`` (no sync for twice its
interval) or ``error`` (with the reason and the next try). The connections
page and every portfolio that reads the connection show the same verdict,
so it is worked out here and nowhere else.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from stonks.connections.models import ConnectionRecord
from stonks.connections.settings import ConnectionsConfig

SyncState = Literal["never_synced", "syncing", "synced", "stale", "error"]

#: A connection is stale once it missed this many of its intervals.
STALE_INTERVALS = 2
#: A sync that began longer ago than this crashed: it no longer counts.
SYNCING_FOR_AT_MOST = timedelta(minutes=10)
#: Imported statement files: no one syncs them, so they never go stale.
CSV_PROVIDER = "csv"


@dataclass(frozen=True)
class SyncFreshness:
    state: SyncState
    last_sync_at: str | None
    #: Why the last sync failed, in plain words (``error`` only).
    reason: str | None
    #: The next automatic try. ``None``: a person must act first.
    next_sync_at: str | None


def sync_freshness(
    record: ConnectionRecord, config: ConnectionsConfig, now: datetime
) -> SyncFreshness:
    state = _state(record, config, now)
    return SyncFreshness(
        state=state,
        last_sync_at=record.last_sync_at,
        reason=record.last_error if state == "error" else None,
        next_sync_at=record.next_sync_at,
    )


def _state(record: ConnectionRecord, config: ConnectionsConfig, now: datetime) -> SyncState:
    started = _parse(record.sync_started_at)
    if started is not None and now - started < SYNCING_FOR_AT_MOST:
        return "syncing"
    # a partial sync left at least one account on older figures
    if record.status == "error" or record.last_sync_status in ("error", "partial"):
        return "error"
    last = _parse(record.last_sync_at)
    if last is None:
        return "never_synced"
    if record.provider != CSV_PROVIDER and now >= stale_at(last, config):
        return "stale"
    return "synced"


def stale_at(last: datetime, config: ConnectionsConfig) -> datetime:
    """When a connection synced at ``last`` turns stale. The interval is the
    one in force at that moment (shorter during market hours)."""
    from stonks.connections.service import next_sync_after

    return last + STALE_INTERVALS * (next_sync_after(last, config) - last)


def _parse(text: str | None) -> datetime | None:
    if not text:
        return None
    at = datetime.fromisoformat(text)
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at
