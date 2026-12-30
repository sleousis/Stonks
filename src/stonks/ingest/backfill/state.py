"""Backfill progress in the state database (migrations 061 and 063): each
unit's status, attempts, cursor and calls, when each phase last listed its
units, the API calls spent per UTC day, and the in-flight guard that
survives a native crash while a unit is written.

Only the thread that runs the backfill touches it (SQLite connections stay
on the thread that opened them); fetch threads report back to it."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from stonks.store.state import SqliteState

#: Rows per INSERT batch when a phase lists its units.
_CHUNK = 5000
#: Longest error text kept per unit.
_ERROR_CHARS = 500

UNIT_STATUSES: tuple[str, ...] = ("pending", "retry", "done", "failed")
#: Runs a unit may crash the process in before it is marked failed.
MAX_CRASHES = 2
#: The error a unit that crashed the process twice is failed with.
CRASH_ERROR = "the process crashed while writing this unit"

#: The status per phase and status, answered from the covering index
#: ``ix_backfill_units_summary`` (migration 065, P49).
SUMMARY_SQL = (
    "SELECT phase, status, COUNT(*) AS n, SUM(calls) AS calls, SUM(rows) AS rows "
    "FROM backfill_units GROUP BY phase, status"
)
#: How many units were fetched before and the newest fetch, per phase and
#: status, from the covering index ``ix_backfill_units_fetched`` (162).
FETCHED_SQL = (
    "SELECT phase, status, COUNT(fetched_at) AS fetched, MAX(fetched_at) AS last "
    "FROM backfill_units GROUP BY phase, status"
)
#: Units marked in flight, read from the partial index
#: ``ix_backfill_units_in_flight`` (migration 065, P49).
IN_FLIGHT_SQL = (
    "SELECT phase, unit_key, crashes FROM backfill_units "
    "WHERE in_flight_at IS NOT NULL ORDER BY phase, unit_key"
)
PHASE_IN_FLIGHT_SQL = (
    "SELECT unit_key FROM backfill_units WHERE phase = ? AND in_flight_at IS NOT NULL "
    "ORDER BY unit_key"
)


@dataclass(frozen=True)
class UnitSpec:
    """A unit a phase lists: its key, the exchange it belongs to (for
    ``--exchanges``) and its priority (lower runs first). ``refresh``: its
    data still changes, so a phase with ``refresh_after`` fetches it again."""

    key: str
    exchange: str | None = None
    priority: int = 0
    refresh: bool = True


@dataclass(frozen=True)
class Unit:
    phase: str
    key: str
    exchange: str | None
    priority: int
    cursor: str | None
    attempts: int
    #: Runs that died while this unit was being written (the runner writes
    #: such a unit on its own, so it cannot take a batch down with it).
    crashes: int = 0
    #: Rows it has stored so far.
    rows: int = 0
    #: When the unit was last fetched in full (``None``: never). Set on a
    #: unit whose turn is a refresh, so a phase can ask for what is new.
    fetched_at: datetime | None = None


@dataclass(frozen=True)
class CrashedUnit:
    """A unit found in flight when a run starts: the last run died while
    writing it. ``status`` is ``retry`` after one crash, ``failed`` after
    ``MAX_CRASHES``."""

    phase: str
    key: str
    crashes: int
    status: str


@dataclass(frozen=True)
class FailedUnit:
    """A unit given up on: its last error, after how many attempts."""

    phase: str
    key: str
    exchange: str | None
    attempts: int
    crashes: int
    error: str | None
    failed_at: datetime


@dataclass(frozen=True)
class PhaseSummary:
    phase: str
    pending: int = 0
    retry: int = 0
    done: int = 0
    failed: int = 0
    calls: int = 0
    #: Calls spent by the done units (the cost of a whole unit).
    done_calls: int = 0
    rows: int = 0
    listed_at: datetime | None = None
    #: The newest fetch of a whole unit.
    fetched_at: datetime | None = None
    #: Units waiting to be fetched again (part of ``pending`` and ``retry``).
    refresh_left: int = 0

    @property
    def remaining(self) -> int:
        return self.pending + self.retry

    @property
    def total(self) -> int:
        return self.pending + self.retry + self.done + self.failed


@dataclass(frozen=True)
class DayCalls:
    day: date
    calls: int
    vendor_used: int | None
    vendor_limit: int | None
    vendor_read_at: datetime | None


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _parse(raw: str | None) -> datetime | None:
    return datetime.fromisoformat(raw) if raw else None


class BackfillState:
    def __init__(self, state: SqliteState, *, clock=None) -> None:
        self._state = state
        self._clock = clock or (lambda: datetime.now(UTC))

    def ready(self) -> bool:
        """Whether migration 061 is applied (``stonks db init``)."""
        return "backfill_units" in self._state.tables()

    # ---- listing ---------------------------------------------------------------

    def add_units(
        self, phase: str, units: Iterable[UnitSpec], *, refresh_after: timedelta | None = None
    ) -> int:
        """Insert the units not stored yet (stored ones keep their progress)
        and stamp the phase as listed. Units last fetched more than
        ``refresh_after`` ago go back in the queue (:meth:`_due`).
        Returns how many were new."""
        now = _iso(self._clock())
        due = self._due(phase, refresh_after)
        again: list[str] = []
        before = self._count(phase)
        chunk: list[tuple[object, ...]] = []

        def flush() -> None:
            with self._state.transaction():
                self._state.con.executemany(
                    "INSERT OR IGNORE INTO backfill_units "
                    "(phase, unit_key, exchange, priority, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    chunk,
                )
            chunk.clear()

        for unit in units:
            if unit.refresh and unit.key in due:
                again.append(unit.key)
            chunk.append((phase, unit.key, unit.exchange, unit.priority, now, now))
            if len(chunk) >= _CHUNK:
                flush()
        if chunk:
            flush()
        self._refresh(phase, again)
        after = self._count(phase)
        self._state.execute(
            "INSERT INTO backfill_phases (phase, listed_at, units) VALUES (?, ?, ?) "
            "ON CONFLICT (phase) DO UPDATE SET listed_at = excluded.listed_at, "
            "units = excluded.units",
            [phase, now, after],
        )
        return after - before

    def refresh_due(self, phase: str, refresh_after: timedelta | None) -> bool:
        """Whether any unit of ``phase`` was last fetched that long ago."""
        return bool(self._due(phase, refresh_after, limit=1))

    def _due(self, phase: str, after: timedelta | None, *, limit: int = -1) -> set[str]:
        """Finished units last fetched more than ``after`` ago. A refresh
        that failed for good is due again too, as long after its last try,
        so an outage never ends the updates of a ticker. One that crashed
        the process stays out."""
        if after is None:
            return set()
        cutoff = _iso(self._clock() - after)
        rows = self._state.sql(
            "SELECT unit_key FROM backfill_units WHERE phase = ? AND status IN ('done', 'failed') "
            "AND fetched_at <= ? AND updated_at <= ? AND crashes < ? LIMIT ?",
            [phase, cutoff, cutoff, MAX_CRASHES, limit],
        )
        return {r["unit_key"] for r in rows}

    def _refresh(self, phase: str, keys: Collection[str]) -> None:
        """Queue ``keys`` for a fresh fetch, from their first step."""
        if not keys:
            return
        with self._state.transaction():
            self._state.con.executemany(
                "UPDATE backfill_units SET status = 'pending', cursor = NULL, attempts = 0, "
                "crashes = 0, last_error = NULL, next_attempt_at = NULL "
                "WHERE phase = ? AND unit_key = ?",
                [(phase, key) for key in keys],
            )

    def listed_at(self, phase: str) -> datetime | None:
        rows = self._state.sql("SELECT listed_at FROM backfill_phases WHERE phase = ?", [phase])
        return _parse(rows[0]["listed_at"]) if rows else None

    def _count(self, phase: str) -> int:
        rows = self._state.sql("SELECT COUNT(*) AS n FROM backfill_units WHERE phase = ?", [phase])
        return int(rows[0]["n"])

    # ---- picking ---------------------------------------------------------------

    def next_units(
        self,
        phase: str,
        limit: int,
        *,
        exchanges: Collection[str] | None = None,
        exclude: Collection[str] = (),
    ) -> list[Unit]:
        """Up to ``limit`` units to run now: pending ones, and retries whose
        wait is over. Units never fetched come first, then refreshes, each by
        priority then key. ``exclude`` keeps units already in flight out."""
        now = _iso(self._clock())
        sql = (
            "SELECT * FROM backfill_units WHERE phase = ? AND "
            "(status = 'pending' OR (status = 'retry' AND "
            "(next_attempt_at IS NULL OR next_attempt_at <= ?)))"
        )
        params: list[object] = [phase, now]
        if exchanges is not None:
            # market-wide units (calendars, macro) belong to no exchange and still run
            marks = ",".join("?" * len(exchanges))
            sql += f" AND (exchange IS NULL OR exchange IN ({marks}))"
            params.extend(exchanges)
        if exclude:
            marks = ",".join("?" * len(exclude))
            sql += f" AND unit_key NOT IN ({marks})"
            params.extend(exclude)
        sql += " ORDER BY fetched_at IS NOT NULL, priority, unit_key LIMIT ?"
        params.append(limit)
        return [
            Unit(
                phase=r["phase"],
                key=r["unit_key"],
                exchange=r["exchange"],
                priority=r["priority"],
                cursor=r["cursor"],
                attempts=r["attempts"],
                crashes=r["crashes"],
                rows=r["rows"],
                fetched_at=_parse(r["fetched_at"]),
            )
            for r in self._state.sql(sql, params)
        ]

    def next_retry_at(
        self, phases: Collection[str], exchanges: Collection[str] | None = None
    ) -> datetime | None:
        """When the earliest waiting retry of ``phases`` may run."""
        if not phases:
            return None
        marks = ",".join("?" * len(phases))
        sql = (
            f"SELECT MIN(next_attempt_at) AS at FROM backfill_units "
            f"WHERE status = 'retry' AND phase IN ({marks})"
        )
        params: list[object] = list(phases)
        if exchanges is not None:
            sql += f" AND (exchange IS NULL OR exchange IN ({','.join('?' * len(exchanges))}))"
            params.extend(exchanges)
        rows = self._state.sql(sql, params)
        return _parse(rows[0]["at"]) if rows else None

    # ---- outcomes --------------------------------------------------------------

    def mark_done(self, unit: Unit, *, calls: int, rows: int, note: str | None = None) -> None:
        now = _iso(self._clock())
        self._state.execute(
            "UPDATE backfill_units SET status = 'done', attempts = ?, calls = calls + ?, rows = rows + ?, "
            "last_error = ?, next_attempt_at = NULL, in_flight_at = NULL, updated_at = ?, "
            "fetched_at = ? WHERE phase = ? AND unit_key = ?",
            [unit.attempts, calls, rows, note, now, now, unit.phase, unit.key],
        )

    def mark_progress(self, unit: Unit, *, cursor: str, calls: int, rows: int) -> None:
        """A step of a unit that runs in steps finished: keep the cursor and
        leave the unit pending for its next step."""
        self._state.execute(
            "UPDATE backfill_units SET status = 'pending', cursor = ?, attempts = 0, "
            "calls = calls + ?, rows = rows + ?, last_error = NULL, next_attempt_at = NULL, "
            "in_flight_at = NULL, updated_at = ? WHERE phase = ? AND unit_key = ?",
            [cursor, calls, rows, _iso(self._clock()), unit.phase, unit.key],
        )

    def mark_failure(
        self,
        unit: Unit,
        *,
        error: str,
        calls: int,
        max_attempts: int,
        backoff: timedelta,
    ) -> str:
        """Count a failed attempt. The unit waits ``backoff`` doubled per
        earlier attempt, or is marked failed after ``max_attempts``.
        Returns the new status."""
        attempts = unit.attempts + 1
        now = self._clock()
        if attempts >= max_attempts:
            status, retry_at = "failed", None
        else:
            status = "retry"
            retry_at = _iso(now + backoff * (2 ** (attempts - 1)))
        self._state.execute(
            "UPDATE backfill_units SET status = ?, attempts = ?, calls = calls + ?, "
            "last_error = ?, next_attempt_at = ?, in_flight_at = NULL, updated_at = ? "
            "WHERE phase = ? AND unit_key = ?",
            [
                status,
                attempts,
                calls,
                error[:_ERROR_CHARS],
                retry_at,
                _iso(now),
                unit.phase,
                unit.key,
            ],
        )
        return status

    def put_off(self, unit: Unit, *, error: str, calls: int, wait: timedelta) -> None:
        """Let a unit wait with its reason, no attempt counted."""
        now = self._clock()
        self._state.execute(
            "UPDATE backfill_units SET status = 'retry', calls = calls + ?, last_error = ?, "
            "next_attempt_at = ?, updated_at = ? WHERE phase = ? AND unit_key = ?",
            [calls, error[:_ERROR_CHARS], _iso(now + wait), _iso(now), unit.phase, unit.key],
        )

    def add_unit_calls(self, unit: Unit, calls: int) -> None:
        """Calls a unit spent on an attempt that was stopped by the budget."""
        if calls:
            self._state.execute(
                "UPDATE backfill_units SET calls = calls + ? WHERE phase = ? AND unit_key = ?",
                [calls, unit.phase, unit.key],
            )

    def retry_failed(self, phases: Collection[str] | None = None) -> int:
        """Give failed units a fresh set of attempts, due now, so a run that
        is already past their phase comes back to them before it ends.
        Returns how many."""
        sql = (
            "UPDATE backfill_units SET status = 'retry', attempts = 0, crashes = 0, "
            "next_attempt_at = ? WHERE status = 'failed'"
        )
        params: list[object] = [_iso(self._clock())]
        if phases:
            sql += f" AND phase IN ({','.join('?' * len(phases))})"
            params.extend(phases)
        return self._state.execute(sql, params).rowcount

    def reopen(self, phase: str, keys: Collection[str]) -> int:
        """Put done units of ``phase`` back in the queue. Returns how many."""
        done = 0
        with self._state.transaction():
            for key in keys:
                done += self._state.execute(
                    "UPDATE backfill_units SET status = 'pending', attempts = 0, crashes = 0"
                    " WHERE phase = ? AND unit_key = ? AND status = 'done'",
                    [phase, key],
                ).rowcount
        return done

    def failed_units(
        self, phases: Collection[str] | None = None, *, limit: int, offset: int = 0
    ) -> tuple[list[FailedUnit], int]:
        """One page of the units given up on, by phase and then newest
        failure first, and how many there are in all."""
        where = "status = 'failed'"
        params: list[object] = []
        # naming the phases lets the (phase, status, ...) index answer
        wanted = list(phases) if phases else self._listed_phases()
        if not wanted:
            return [], 0
        where = f"phase IN ({','.join('?' * len(wanted))}) AND {where}"
        params.extend(wanted)
        total = self._state.sql(f"SELECT COUNT(*) AS n FROM backfill_units WHERE {where}", params)
        rows = self._state.sql(
            "SELECT phase, unit_key, exchange, attempts, crashes, last_error, updated_at "
            f"FROM backfill_units WHERE {where} "
            "ORDER BY phase, updated_at DESC, unit_key LIMIT ? OFFSET ?",
            [*params, limit, offset],
        )
        units = [
            FailedUnit(
                phase=r["phase"],
                key=r["unit_key"],
                exchange=r["exchange"],
                attempts=int(r["attempts"]),
                crashes=int(r["crashes"]),
                error=r["last_error"],
                failed_at=datetime.fromisoformat(r["updated_at"]),
            )
            for r in rows
        ]
        return units, int(total[0]["n"])

    def _listed_phases(self) -> list[str]:
        return [r["phase"] for r in self._state.sql("SELECT phase FROM backfill_phases")]

    # ---- the in-flight guard ---------------------------------------------------

    def begin_write(self, units: Iterable[Unit]) -> None:
        """Mark ``units`` as being written and count the attempt, in its own
        commit, before the lake write starts. A native crash (no Python
        exception, nothing after it runs) leaves the mark for the next run."""
        now = _iso(self._clock())
        rows = [(now, now, u.phase, u.key) for u in units]
        if not rows:
            return
        with self._state.transaction():
            self._state.con.executemany(
                "UPDATE backfill_units SET in_flight_at = ?, attempts = attempts + 1, "
                "updated_at = ? WHERE phase = ? AND unit_key = ?",
                rows,
            )

    def end_write(self, units: Iterable[Unit]) -> None:
        """Clear the mark of ``units`` (the write returned or raised)."""
        rows = [(u.phase, u.key) for u in units]
        if not rows:
            return
        with self._state.transaction():
            self._state.con.executemany(
                "UPDATE backfill_units SET in_flight_at = NULL "
                "WHERE phase = ? AND unit_key = ? AND in_flight_at IS NOT NULL",
                rows,
            )

    def in_flight(self, phase: str) -> list[str]:
        """Keys of the units of ``phase`` marked as being written."""
        rows = self._state.sql(PHASE_IN_FLIGHT_SQL, [phase])
        return [r["unit_key"] for r in rows]

    def recover_crashed(self, max_crashes: int = MAX_CRASHES) -> list[CrashedUnit]:
        """Call when a run starts, before any unit is picked. Every unit
        still marked in flight was being written when the last run died:
        count the crash, then let it run again (written on its own) or,
        after ``max_crashes``, mark it failed so the run moves past it."""
        rows = self._state.sql(IN_FLIGHT_SQL)
        if not rows:
            return []
        now = _iso(self._clock())
        out: list[CrashedUnit] = []
        updates: list[tuple[object, ...]] = []
        for r in rows:
            crashes = int(r["crashes"]) + 1
            if crashes >= max_crashes:
                status, error = "failed", CRASH_ERROR
            else:
                status, error = "retry", f"{CRASH_ERROR} (it is written on its own next)"
            out.append(CrashedUnit(r["phase"], r["unit_key"], crashes, status))
            updates.append((status, crashes, error, now, r["phase"], r["unit_key"]))
        with self._state.transaction():
            self._state.con.executemany(
                "UPDATE backfill_units SET status = ?, crashes = ?, last_error = ?, "
                "in_flight_at = NULL, next_attempt_at = NULL, updated_at = ? "
                "WHERE phase = ? AND unit_key = ?",
                updates,
            )
        return out

    def done_since(self, phase: str) -> dict[str, date]:
        """Each done unit of ``phase`` and the UTC day it finished."""
        rows = self._state.sql(
            "SELECT unit_key, updated_at FROM backfill_units WHERE phase = ? AND status = 'done'",
            [phase],
        )
        return {r["unit_key"]: datetime.fromisoformat(r["updated_at"]).date() for r in rows}

    # ---- calls per day ---------------------------------------------------------

    def add_calls(self, day: date, calls: int) -> None:
        if calls <= 0:
            return
        self._state.execute(
            "INSERT INTO backfill_calls (day, calls) VALUES (?, ?) "
            "ON CONFLICT (day) DO UPDATE SET calls = calls + excluded.calls",
            [day.isoformat(), calls],
        )

    def record_vendor_usage(
        self, day: date, used: int, limit: int | None, read_at: datetime
    ) -> None:
        self._state.execute(
            "INSERT INTO backfill_calls (day, calls, vendor_used, vendor_limit, vendor_read_at) "
            "VALUES (?, 0, ?, ?, ?) ON CONFLICT (day) DO UPDATE SET "
            "vendor_used = excluded.vendor_used, vendor_limit = excluded.vendor_limit, "
            "vendor_read_at = excluded.vendor_read_at",
            [day.isoformat(), used, limit, _iso(read_at)],
        )

    def calls_on(self, day: date) -> DayCalls:
        rows = self._state.sql("SELECT * FROM backfill_calls WHERE day = ?", [day.isoformat()])
        if not rows:
            return DayCalls(day, 0, None, None, None)
        r = rows[0]
        return DayCalls(
            day=day,
            calls=int(r["calls"]),
            vendor_used=r["vendor_used"],
            vendor_limit=r["vendor_limit"],
            vendor_read_at=_parse(r["vendor_read_at"]),
        )

    def recent_calls(self, days: int) -> list[DayCalls]:
        rows = self._state.sql("SELECT day FROM backfill_calls ORDER BY day DESC LIMIT ?", [days])
        return [self.calls_on(date.fromisoformat(r["day"])) for r in rows]

    # ---- summary ---------------------------------------------------------------

    def summary(self) -> dict[str, PhaseSummary]:
        out: dict[str, dict[str, object]] = {}
        for r in self._state.sql(SUMMARY_SQL):
            entry = out.setdefault(r["phase"], {"phase": r["phase"], "calls": 0, "rows": 0})
            entry[r["status"]] = int(r["n"])
            if r["status"] == "done":
                entry["done_calls"] = int(r["calls"] or 0)
            entry["calls"] = int(entry["calls"]) + int(r["calls"] or 0)  # type: ignore[arg-type]
            entry["rows"] = int(entry["rows"]) + int(r["rows"] or 0)  # type: ignore[arg-type]
        for r in self._state.sql("SELECT phase, listed_at FROM backfill_phases"):
            entry = out.setdefault(r["phase"], {"phase": r["phase"]})
            entry["listed_at"] = _parse(r["listed_at"])
        for r in self._state.sql(FETCHED_SQL):
            entry = out.setdefault(r["phase"], {"phase": r["phase"]})
            if r["status"] == "done":
                entry["fetched_at"] = _parse(r["last"])
            elif r["status"] in ("pending", "retry"):
                entry["refresh_left"] = int(entry.get("refresh_left", 0)) + int(r["fetched"])  # type: ignore[call-overload]
        return {k: PhaseSummary(**v) for k, v in out.items()}  # type: ignore[arg-type]
