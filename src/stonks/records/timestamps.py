"""Outside timestamps of a record's newest public entry (REQ-LEAD-SEAL-4).

The owner of the PC could drop the triggers and rebuild the whole chain,
so a record whose owner turned this on also gets a timestamp from a
service Stonks does not control (decision LEAD12). The ``record_timestamps``
job, never the trading run, sends the newest public hash to the service:

- only the 32 bytes of that hash leave the PC, and the public entry holds
  a salted hash of the private one, so nothing can be guessed from it;
- each try is one row of ``record_timestamps``, kept for good;
- a failed try is retried after ``retry_minutes`` and shown in the status,
  and the newest entry is overdue when it has no stamp after ``due_hours``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.logging import get_logger
from stonks.records.seal import get_record, list_records
from stonks.records.settings import OutsideTimestampSettings
from stonks.records.stamping import TimestampError, TimestampService
from stonks.store.state import SqliteState

_log = get_logger("stonks.records.timestamps")


@dataclass(frozen=True)
class Stamp:
    """One try to timestamp an entry."""

    record_id: str
    seq: int
    public_hash: str
    service: str
    ok: bool
    receipt: str | None
    error: str | None
    attempted_at: str


def _parse(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def set_outside_timestamps(
    state: SqliteState,
    record_id: str,
    *,
    on: bool,
    actor: str,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    """Turn outside timestamps of a record on or off. Each change is a new
    row, the newest wins."""
    get_record(state, record_id)  # raises RecordError for an unknown record
    state.execute(
        "INSERT INTO record_timestamp_switches (record_id, enabled, actor, created_at)"
        " VALUES (?, ?, ?, ?)",
        [record_id, 1 if on else 0, actor, iso_now(clock)],
    )


def outside_timestamps_on(state: SqliteState, record_id: str) -> bool:
    rows = state.sql(
        "SELECT enabled FROM record_timestamp_switches WHERE record_id = ?"
        " ORDER BY id DESC LIMIT 1",
        [record_id],
    )
    return bool(rows) and bool(rows[0]["enabled"])


def _newest(state: SqliteState, record_id: str) -> Any | None:
    rows = state.sql(
        "SELECT seq, public_hash, created_at FROM record_public WHERE record_id = ?"
        " ORDER BY seq DESC LIMIT 1",
        [record_id],
    )
    return rows[0] if rows else None


def _tries(state: SqliteState, record_id: str, seq: int, public_hash: str) -> list[Any]:
    return list(
        state.sql(
            "SELECT * FROM record_timestamps WHERE record_id = ? AND seq = ? AND public_hash = ?"
            " ORDER BY id",
            [record_id, seq, public_hash],
        )
    )


def _write(state: SqliteState, stamp: Stamp) -> None:
    state.execute(
        "INSERT INTO record_timestamps (record_id, seq, public_hash, service, ok, receipt,"
        " error, attempted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            stamp.record_id,
            stamp.seq,
            stamp.public_hash,
            stamp.service,
            1 if stamp.ok else 0,
            stamp.receipt,
            stamp.error,
            stamp.attempted_at,
        ],
    )


def stamp_due(
    state: SqliteState,
    *,
    service: TimestampService,
    settings: OutsideTimestampSettings,
    clock: Clock = SYSTEM_CLOCK,
) -> list[Stamp]:
    """Try once to timestamp the newest public entry of every record with
    the switch on, unless it already has a stamp or its last try failed
    less than ``retry_minutes`` ago. A failure is written and logged and
    never raised, so one record never stops the others."""
    out: list[Stamp] = []
    now = clock.now()
    wait = timedelta(minutes=settings.retry_minutes)
    for record in list_records(state):
        if not outside_timestamps_on(state, record.id):
            continue
        newest = _newest(state, record.id)
        if newest is None:
            continue
        seq, public_hash = int(newest["seq"]), str(newest["public_hash"])
        tries = _tries(state, record.id, seq, public_hash)
        if any(t["ok"] for t in tries):
            continue
        if tries and now - _parse(tries[-1]["attempted_at"]) < wait:
            continue
        receipt: str | None = None
        error: str | None = None
        try:
            receipt = service.stamp(bytes.fromhex(public_hash))
        except TimestampError as exc:
            error = str(exc)
        except Exception as exc:  # an outside service never breaks the job
            error = f"the timestamp service failed ({type(exc).__name__}: {exc})"
        stamp = Stamp(
            record_id=record.id,
            seq=seq,
            public_hash=public_hash,
            service=service.name,
            ok=receipt is not None,
            receipt=receipt,
            error=error,
            attempted_at=iso_now(clock),
        )
        _write(state, stamp)
        if stamp.ok:
            _log.info("record.timestamped", record_id=record.id, seq=seq, service=service.name)
        else:
            _log.warning("record.timestamp_failed", record_id=record.id, seq=seq, error=error)
        out.append(stamp)
    return out


def timestamp_status(
    state: SqliteState,
    record_id: str,
    *,
    settings: OutsideTimestampSettings,
    clock: Clock = SYSTEM_CLOCK,
) -> dict[str, Any]:
    """Where the outside timestamps of a record stand: the switch, the
    newest entry, the newest stamped entry, the last error and whether the
    newest entry is overdue."""
    get_record(state, record_id)
    on = outside_timestamps_on(state, record_id)
    newest = _newest(state, record_id)
    stamped = state.sql(
        "SELECT seq, service, attempted_at FROM record_timestamps WHERE record_id = ? AND ok = 1"
        " ORDER BY seq DESC, id DESC LIMIT 1",
        [record_id],
    )
    out: dict[str, Any] = {
        "record_id": record_id,
        "on": on,
        "newest_seq": None,
        "stamped_seq": int(stamped[0]["seq"]) if stamped else None,
        "stamped_at": stamped[0]["attempted_at"] if stamped else None,
        "service": stamped[0]["service"] if stamped else None,
        "attempts": 0,
        "last_error": None,
        "last_try_at": None,
        "overdue": False,
    }
    if newest is None:
        return out
    seq, public_hash = int(newest["seq"]), str(newest["public_hash"])
    tries = _tries(state, record_id, seq, public_hash)
    done = any(t["ok"] for t in tries)
    out["newest_seq"] = seq
    out["attempts"] = len(tries)
    if tries:
        out["last_try_at"] = tries[-1]["attempted_at"]
        if not tries[-1]["ok"]:
            out["last_error"] = tries[-1]["error"]
    if on and not done:
        age = clock.now() - _parse(newest["created_at"])
        out["overdue"] = age > timedelta(hours=settings.due_hours)
    return out


def run_record_timestamps(state: SqliteState, settings: OutsideTimestampSettings) -> dict[str, Any]:
    """The ``record_timestamps`` job: one pass of :func:`stamp_due` with the
    service the settings name. Skipped while no record has the switch on,
    so nothing is built or sent."""
    from stonks.records.seal import records_enabled
    from stonks.records.stamping import build_service

    if not records_enabled(state) or not any(
        outside_timestamps_on(state, r.id) for r in list_records(state)
    ):
        return {"skipped": True, "reason": "no record has outside timestamps on"}
    stamps = stamp_due(state, service=build_service(settings), settings=settings)
    return {
        "stamped": sum(1 for s in stamps if s.ok),
        "failed": [s.record_id for s in stamps if not s.ok],
    }
