"""How fresh a connection is (REQ-EXEC-CONN-12)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from stonks.connections.models import ConnectionRecord
from stonks.connections.service import next_sync_after
from stonks.connections.settings import ConnectionsConfig
from stonks.connections.sync_state import STALE_INTERVALS, sync_freshness

CONFIG = ConnectionsConfig()
#: A Tuesday, 11:00 in New York.
NOW = datetime(2026, 3, 3, 16, 0, tzinfo=UTC)


def record(**changes) -> ConnectionRecord:
    base = ConnectionRecord(
        id="c1", user_id="u", provider="fake", label=None, external_user_id=None, status="active",
        last_sync_at=NOW.isoformat(), last_sync_status="ok", last_error=None,
        consecutive_failures=0, next_sync_at=None, created_at=NOW.isoformat(),
        updated_at=NOW.isoformat(),
    )  # fmt: skip
    return replace(base, **changes)


def state(rec: ConnectionRecord, now: datetime = NOW) -> str:
    return sync_freshness(rec, CONFIG, now).state


def test_never_synced_then_synced():
    assert state(record(last_sync_at=None, last_sync_status=None)) == "never_synced"
    assert state(record()) == "synced"


def test_stale_starts_at_two_intervals():
    interval = next_sync_after(NOW, CONFIG) - NOW
    edge = NOW + 2 * interval
    assert state(record(), edge - timedelta(seconds=1)) == "synced"
    assert state(record(), edge) == "stale"


def test_a_market_holiday_syncs_like_a_night():
    holiday = datetime(2026, 9, 7, 16, 0, tzinfo=UTC)  # Labor Day, noon in New York
    off_hours = timedelta(minutes=CONFIG.off_hours_sync_minutes)
    assert next_sync_after(holiday, CONFIG) - holiday == off_hours
    assert next_sync_after(NOW, CONFIG) - NOW < off_hours


def test_an_imported_file_never_goes_stale():
    assert state(record(provider="csv"), NOW + timedelta(days=400)) == "synced"


def test_syncing_ends_by_itself_after_a_crash():
    rec = record(sync_started_at=NOW.isoformat())
    assert state(rec, NOW + timedelta(minutes=1)) == "syncing"
    assert state(rec, NOW + timedelta(minutes=11)) == "synced"


@pytest.mark.parametrize("bad", [{"status": "error"}, {"last_sync_status": "error"},
                                 {"last_sync_status": "partial"}])  # fmt: skip
def test_a_failure_says_why_and_when_it_tries_again(bad):
    later = (NOW + timedelta(hours=1)).isoformat()
    got = sync_freshness(record(last_error="busy", next_sync_at=later, **bad), CONFIG, NOW)
    assert (got.state, got.reason, got.next_sync_at) == ("error", "busy", later)
    assert sync_freshness(record(last_error="old"), CONFIG, NOW).reason is None


def test_a_running_sync_is_marked_and_unmarked(service, alice, state, monkeypatch):
    rec = service.connect_with_keys(alice, "fake", {"token": "demo-token-1234"})
    seen: list[str] = []
    original = service._apply

    def spy(scope, fetched):
        seen.append(service.freshness(service.get(alice, rec.id)).state)
        return original(scope, fetched)

    monkeypatch.setattr(service, "_apply", spy)
    service.sync(alice, rec.id)
    assert seen == ["syncing"]
    assert service.freshness(service.get(alice, rec.id)).state == "synced"


def test_the_sync_job_comes_round_before_a_healthy_connection_turns_stale():
    """A sync ends a little after the run that began it, so it is not due yet
    one interval later. The run after that must still come in time."""
    from stonks.scheduling.config import SchedulerConfig

    [job] = [j for j in SchedulerConfig().jobs if j.name == "connections_sync"]
    shortest = ConnectionsConfig().market_hours_sync_minutes
    assert shortest + 2 * job.trigger.every_minutes <= STALE_INTERVALS * shortest
