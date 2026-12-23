"""Outside timestamps of a sealed record (REQ-LEAD-SEAL-4, decision LEAD12).

The record's owner turns them on. Then the newest public entry gets a
timestamp from a service Stonks does not control within 24 hours. Only
its hash leaves the PC, a failure is retried and shown, and the trading
run never waits for it.
"""

from __future__ import annotations

import base64
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta

import httpx2
import pytest

from stonks.core.clock import FixedClock
from stonks.records import declare_record, list_entries, seal_due
from stonks.records.settings import OutsideTimestampSettings
from stonks.records.stamping import (
    TimestampError,
    TimestampService,
    build_service,
    registered_services,
)
from stonks.records.stamping.opentimestamps import OpenTimestampsService
from stonks.records.timestamps import (
    outside_timestamps_on,
    set_outside_timestamps,
    stamp_due,
    timestamp_status,
)

PF = "pf_stamped"
DECLARED = FixedClock(datetime(2027, 1, 4, 18, 0, tzinfo=UTC))
SEALED = FixedClock(datetime(2027, 1, 6, 22, 0, tzinfo=UTC))
SETTINGS = OutsideTimestampSettings(retry_minutes=60, due_hours=24)


class RecordingService(TimestampService):
    """Stands in for the outside service and keeps what it was sent."""

    name = "recording"

    def __init__(self, fail: int = 0) -> None:
        self.sent: list[bytes] = []
        self.fail = fail

    def stamp(self, digest: bytes) -> str:
        self.sent.append(digest)
        if self.fail:
            self.fail -= 1
            raise TimestampError("the service did not answer")
        return base64.b64encode(b"receipt:" + digest).decode("ascii")


@pytest.fixture(autouse=True)
def _book(state):
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES (?, 'usr_owner', 'Stamped book', 'simulated', '2026-01-01')",
        [PF],
    )


def _snapshot(state, day: str, value: float) -> None:
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
        " total_value, portfolio_id, source) VALUES (NULL, ?, ?, ?, '{}', ?, ?, 'tick')",
        [day, f"{day}T21:00:00Z", value, value, PF],
    )


def _record(state):
    record = declare_record(
        state,
        portfolio_id=PF,
        name="Momentum",
        benchmark="SPY.US",
        start_date=date(2027, 1, 5),
        versions={"momentum": "v3"},
        rules={},
        actor="user:trader",
        clock=DECLARED,
    )
    _snapshot(state, "2027-01-04", 10_000.0)
    _snapshot(state, "2027-01-05", 10_100.0)
    _snapshot(state, "2027-01-06", 10_200.0)
    seal_due(state, record.id, date(2027, 1, 6), clock=SEALED)
    return record


def _at(hours: float) -> FixedClock:
    return FixedClock(SEALED.now() + timedelta(hours=hours))


def test_off_until_the_owner_turns_it_on(state):
    record = _record(state)
    service = RecordingService()

    assert not outside_timestamps_on(state, record.id)
    assert stamp_due(state, service=service, settings=SETTINGS, clock=_at(1)) == []
    assert service.sent == []
    assert timestamp_status(state, record.id, settings=SETTINGS, clock=_at(1))["on"] is False


def test_only_the_hash_of_the_newest_public_entry_leaves_the_pc(state):
    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))
    service = RecordingService()

    stamps = stamp_due(state, service=service, settings=SETTINGS, clock=_at(1))

    newest = list_entries(state, record.id)[-1]
    assert service.sent == [bytes.fromhex(newest.public_hash)]
    assert len(service.sent[0]) == 32  # a SHA-256, nothing else
    assert [(s.seq, s.ok) for s in stamps] == [(newest.seq, True)]
    # the public hash is over a salted private hash: the money figures
    # never appear in what is sent
    assert "10200" not in service.sent[0].hex()
    status = timestamp_status(state, record.id, settings=SETTINGS, clock=_at(1))
    assert status["on"] is True
    assert status["stamped_seq"] == newest.seq
    assert status["overdue"] is False
    assert status["last_error"] is None


def test_a_stamped_entry_is_not_sent_again(state):
    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))
    service = RecordingService()
    stamp_due(state, service=service, settings=SETTINGS, clock=_at(1))

    assert stamp_due(state, service=service, settings=SETTINGS, clock=_at(5)) == []
    assert len(service.sent) == 1


def test_a_new_session_gets_its_own_stamp(state):
    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))
    service = RecordingService()
    stamp_due(state, service=service, settings=SETTINGS, clock=_at(1))
    _snapshot(state, "2027-01-07", 10_150.0)
    seal_due(state, record.id, date(2027, 1, 7), clock=_at(24))

    stamp_due(state, service=service, settings=SETTINGS, clock=_at(25))

    newest = list_entries(state, record.id)[-1]
    assert service.sent[-1] == bytes.fromhex(newest.public_hash)
    assert len(service.sent) == 2


def test_a_failure_is_shown_and_retried_after_the_wait(state):
    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))
    service = RecordingService(fail=1)

    first = stamp_due(state, service=service, settings=SETTINGS, clock=_at(1))
    assert [s.ok for s in first] == [False]
    status = timestamp_status(state, record.id, settings=SETTINGS, clock=_at(1))
    assert status["last_error"] == "the service did not answer"
    assert status["stamped_seq"] is None

    # within the wait nothing is sent again
    assert stamp_due(state, service=service, settings=SETTINGS, clock=_at(1.5)) == []
    assert len(service.sent) == 1

    again = stamp_due(state, service=service, settings=SETTINGS, clock=_at(2.1))
    assert [s.ok for s in again] == [True]
    status = timestamp_status(state, record.id, settings=SETTINGS, clock=_at(2.1))
    assert status["last_error"] is None
    assert status["attempts"] == 2


def test_an_unexpected_error_never_escapes(state):
    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))

    class Broken(RecordingService):
        def stamp(self, digest: bytes) -> str:
            raise RuntimeError("socket closed")

    stamps = stamp_due(state, service=Broken(), settings=SETTINGS, clock=_at(1))

    assert [s.ok for s in stamps] == [False]
    assert "socket closed" in (stamps[0].error or "")


def test_an_entry_without_a_stamp_after_24_hours_is_overdue(state):
    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))
    stamp_due(state, service=RecordingService(fail=5), settings=SETTINGS, clock=_at(1))

    assert timestamp_status(state, record.id, settings=SETTINGS, clock=_at(23))["overdue"] is False
    assert timestamp_status(state, record.id, settings=SETTINGS, clock=_at(25))["overdue"] is True


def test_turning_it_off_stops_the_stamps(state):
    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))
    set_outside_timestamps(state, record.id, on=False, actor="user:trader", clock=_at(0.5))
    service = RecordingService()

    assert stamp_due(state, service=service, settings=SETTINGS, clock=_at(1)) == []
    assert service.sent == []


def test_the_switch_needs_a_known_record(state):
    from stonks.records import RecordError

    with pytest.raises(RecordError, match="no record"):
        set_outside_timestamps(state, "rec_missing", on=True, actor="user:trader")


def test_switches_and_stamps_are_never_changed(state):
    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))
    stamp_due(state, service=RecordingService(), settings=SETTINGS, clock=_at(1))
    for table in ("record_timestamp_switches", "record_timestamps"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            state.execute(f"DELETE FROM {table}")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            state.execute(f"UPDATE {table} SET record_id = 'x'")


def test_the_trading_run_never_waits_for_a_stamp(state):
    """Sealing writes no stamp: stamps come from their own job, so a slow
    or failing service can never hold a trading run back."""
    from stonks.production.hooks.record_seal import RecordSealHook
    from stonks.scheduling.config import SchedulerConfig

    record = _record(state)
    set_outside_timestamps(state, record.id, on=True, actor="user:trader", clock=_at(0))
    import inspect

    assert "stamp" not in inspect.getsource(RecordSealHook)
    jobs = {job.name: job for job in SchedulerConfig().jobs}
    job = jobs["record_timestamps"]
    assert job.action == "record_timestamps"
    assert job.lane in (None, "general")
    assert job.trigger.type == "interval"
    assert state.sql("SELECT COUNT(*) AS n FROM record_timestamps")[0]["n"] == 0


# ---- the services ---------------------------------------------------------------------


def test_the_services_come_from_a_registry():
    names = registered_services()
    assert "opentimestamps" in names
    service = build_service(OutsideTimestampSettings())
    assert isinstance(service, OpenTimestampsService)
    with pytest.raises(TimestampError, match="no timestamp service"):
        build_service(OutsideTimestampSettings(service="nope"))


def test_opentimestamps_posts_only_the_digest():
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, content=b"\x00ots-pending")

    service = OpenTimestampsService(
        calendars=["https://cal.example"],
        timeout_seconds=5,
        transport=httpx2.MockTransport(handler),
    )
    digest = bytes(range(32))

    receipt = service.stamp(digest)

    assert base64.b64decode(receipt) == b"\x00ots-pending"
    assert len(seen) == 1
    assert str(seen[0].url) == "https://cal.example/digest"
    assert seen[0].method == "POST"
    assert seen[0].content == digest
    assert "cookie" not in {k.lower() for k in seen[0].headers}


def test_opentimestamps_tries_the_next_calendar_then_fails_plainly():
    calls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.host)
        if request.url.host == "b.example":
            return httpx2.Response(200, content=b"ok")
        return httpx2.Response(503)

    service = OpenTimestampsService(
        calendars=["https://a.example", "https://b.example"],
        timeout_seconds=5,
        transport=httpx2.MockTransport(handler),
    )
    assert base64.b64decode(service.stamp(bytes(32))) == b"ok"
    assert calls == ["a.example", "b.example"]

    down = OpenTimestampsService(
        calendars=["https://a.example"],
        timeout_seconds=5,
        transport=httpx2.MockTransport(lambda r: httpx2.Response(500)),
    )
    with pytest.raises(TimestampError, match=r"a\.example"):
        down.stamp(bytes(32))


def test_opentimestamps_refuses_anything_but_a_sha256():
    service = OpenTimestampsService(calendars=["https://a.example"], timeout_seconds=5)
    with pytest.raises(TimestampError, match="32 bytes"):
        service.stamp(json.dumps({"value": 10200}).encode())


# ---- stonks record timestamps / stamp -------------------------------------------------


@pytest.fixture
def cli(state, monkeypatch):
    from contextlib import contextmanager

    from typer.testing import CliRunner

    from stonks import cli_records

    @contextmanager
    def same_state():
        yield state

    monkeypatch.setattr(cli_records, "_state", same_state)
    monkeypatch.setattr(cli_records, "_timestamp_settings", lambda: SETTINGS)
    runner = CliRunner()
    return lambda *args: runner.invoke(cli_records.app, list(args))


def test_the_cli_turns_timestamps_on_and_shows_a_failure(state, cli, monkeypatch):
    record = _record(state)
    off = cli("timestamps", record.id)
    assert off.exit_code == 0 and "off" in off.output

    assert cli("timestamps", record.id, "--on").exit_code == 0
    assert outside_timestamps_on(state, record.id)

    import stonks.records.stamping as stamping

    monkeypatch.setattr(stamping, "build_service", lambda settings: RecordingService(fail=1))
    stamped = cli("stamp")
    assert stamped.exit_code == 0 and "failed 1" in stamped.output

    shown = cli("timestamps", record.id, "--json")
    status = json.loads(shown.output)
    assert status["on"] is True
    assert status["last_error"] == "the service did not answer"
    plain = cli("timestamps", record.id)
    assert "the service did not answer" in plain.output

    assert cli("timestamps", record.id, "--off").exit_code == 0
    assert cli("stamp").output.strip() == "no record has outside timestamps on"
