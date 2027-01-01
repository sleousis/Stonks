"""Lineages and looks: how often a person saw how a strategy did.

A **lineage** is one person's strategy with its copies, versions and renamed
twins (REQ-FLOW-HONEST-3). It holds hashes of what the rules mean, never the
rules, so it outlives the draft. It has a **practice end**, the last day its
tests may read, which only moves forward.

A **look** is one performance result shown: one distinct set of meaning,
window, names, costs, cash, fill rule and interval (REQ-FLOW-HONEST-2). Every
run of it is a row in ``flow_look_runs``: ``open`` while it runs, ``shown``
once it gave a figure, ``returned`` when it failed or was stopped before one.
A look counts while one of its runs is open or shown, so opening the same
result again adds nothing.

:class:`LineageStore` is the one writer of the ``flow_*`` tables. Which
strategy is a flow, and where its window ends, is decided in
:mod:`stonks.app.fair_tests`.
"""

from __future__ import annotations

import uuid
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np

from stonks.lab.trials import LineageEvidence, LookSeries
from stonks.store.state import SqliteState

__all__ = ["Carried", "Lineage", "LineageStore", "Look", "PracticeMove"]

#: A run outside a job (the shell) that never ended is given back after this.
_ABANDONED_AFTER = timedelta(hours=24)
#: Return series handed to the luck bar, the latest first.
_MAX_SERIES = 200

#: A look somebody saw, or is about to.
_COUNTS = (
    "EXISTS (SELECT 1 FROM flow_look_runs r WHERE r.look_id = k.id"
    " AND r.status IN ('open', 'shown'))"
)
#: The job of an open run already scored a trial: its figures can be read.
_SCORED = (
    "EXISTS (SELECT 1 FROM lab_runs l JOIN lab_trials t ON t.run_id = l.id"
    " WHERE l.job_id = r.run_key AND t.status = 'ok')"
)


@dataclass(frozen=True)
class Lineage:
    id: str
    owner_id: str | None
    practice_end: date | None
    seen_until: date | None
    lockbox_opened_at: str | None
    created_at: str
    #: Results and settings already seen on the strategy this one was copied
    #: from, as they were then (REQ-LEAD-LIB-6).
    copied_looks: int = 0
    copied_tries: int = 0
    #: Results another person had seen before the file this one came from.
    earlier_checks: int = 0
    #: It came from a file that did not prove how often it was checked.
    earlier_unknown: bool = False

    @property
    def checks_before(self) -> int:
        """Results others had seen of it before its owner had it."""
        return self.earlier_checks + self.copied_looks


@dataclass(frozen=True)
class Carried:
    """The past of a strategy as a copy takes it to another person
    (REQ-FLOW-SHARE-2)."""

    checks: int
    unknown: bool
    practice_end: date | None
    seen_until: date | None
    lockbox_opened_at: str | None


@dataclass(frozen=True)
class PracticeMove:
    from_day: date | None
    to_day: date
    moved_at: str


@dataclass(frozen=True)
class Look:
    """One run of one look, as it was opened."""

    id: int
    lineage_id: str
    run_key: str
    #: Nobody saw this result before.
    new: bool


class LineageStore:
    def __init__(self, state: SqliteState, *, now: datetime | None = None) -> None:
        self.state = state
        self._fixed_now = now

    def _now(self) -> datetime:
        return self._fixed_now or datetime.now(UTC)

    def _stamp(self) -> str:
        return self._now().isoformat(timespec="seconds")

    # ---- lineages ----------------------------------------------------------

    def owner(self, sender: str | None) -> str | None:
        """Whose lineages a ``sender`` adds to. The shell and services have
        no person: on an install with one person they are that person, as
        for drafts and jobs."""
        if sender is not None:
            return sender
        rows = self.state.sql("SELECT id FROM users WHERE kind = 'human' LIMIT 2")
        return str(rows[0]["id"]) if len(rows) == 1 else None

    def start(self, owner_id: str | None, *, practice_end: date | None) -> Lineage:
        lineage_id = f"lin_{uuid.uuid4().hex[:16]}"
        self.state.execute(
            "INSERT INTO flow_lineages (id, owner_id, practice_end, created_at)"
            " VALUES (?, ?, ?, ?)",
            [lineage_id, owner_id, _text(practice_end), self._stamp()],
        )
        return self.get(lineage_id)

    def start_from(self, owner_id: str | None, past: Carried) -> Lineage:
        """A line of its own that begins with another person's numbers."""
        with self.state.transaction():
            lineage = self.start(owner_id, practice_end=past.practice_end)
            self.came_from_file(lineage.id, checks=past.checks, unknown=past.unknown)
            if past.seen_until is not None:
                self.saw_until(lineage.id, past.seen_until)
            if past.lockbox_opened_at is not None:
                self.opened_lockbox(lineage.id, at=past.lockbox_opened_at)
            return self.get(lineage.id)

    def get(self, lineage_id: str) -> Lineage:
        """The lineage, or the one it was joined into."""
        for _ in range(64):
            rows = self.state.sql("SELECT * FROM flow_lineages WHERE id = ?", [lineage_id])
            if not rows:
                raise KeyError(lineage_id)
            row = rows[0]
            if row["merged_into"] is None:
                return Lineage(
                    id=str(row["id"]),
                    owner_id=row["owner_id"],
                    practice_end=_day(row["practice_end"]),
                    seen_until=_day(row["seen_until"]),
                    lockbox_opened_at=row["lockbox_opened_at"],
                    created_at=str(row["created_at"]),
                    copied_looks=int(row["copied_looks"]),
                    copied_tries=int(row["copied_tries"]),
                    earlier_checks=int(row["earlier_checks"]),
                    earlier_unknown=bool(row["earlier_unknown"]),
                )
            lineage_id = str(row["merged_into"])
        raise KeyError(lineage_id)  # pragma: no cover - joins never make a ring

    def came_from_file(self, lineage_id: str, *, checks: int, unknown: bool) -> None:
        """What a strategy file says of its past (REQ-FLOW-HONEST-15)."""
        self.state.execute(
            "UPDATE flow_lineages SET earlier_checks = ?, earlier_unknown = ? WHERE id = ?",
            [max(0, checks), int(unknown), lineage_id],
        )

    def fix_practice_end(self, lineage_id: str, day: date) -> None:
        """Set the practice end of a lineage that has none yet."""
        self.state.execute(
            "UPDATE flow_lineages SET practice_end = ? WHERE id = ? AND practice_end IS NULL",
            [day.isoformat(), lineage_id],
        )

    def move_practice_end(self, lineage_id: str, day: date, *, moved_by: str | None) -> Lineage:
        """Move the practice end forward and log it. The months it releases
        count as seen (REQ-FLOW-HONEST-16)."""
        with self.state.transaction():
            lineage = self.get(lineage_id)
            if lineage.practice_end is not None and day <= lineage.practice_end:
                raise ValueError(
                    f"the practice end is {lineage.practice_end} and only moves forward"
                )
            self._log_move(lineage.id, lineage.practice_end, day, moved_by)
            self.state.execute(
                "UPDATE flow_lineages SET practice_end = ? WHERE id = ?",
                [day.isoformat(), lineage.id],
            )
            self.saw_until(lineage.id, day)
            return self.get(lineage.id)

    def _log_move(self, lineage_id: str, old: date | None, new: date, who: str | None) -> None:
        self.state.execute(
            "INSERT INTO flow_practice_moves (lineage_id, from_day, to_day, moved_by, moved_at)"
            " VALUES (?, ?, ?, ?, ?)",
            [lineage_id, _text(old), new.isoformat(), who, self._stamp()],
        )

    def moves(self, lineage_id: str) -> list[PracticeMove]:
        rows = self.state.sql(
            "SELECT * FROM flow_practice_moves WHERE lineage_id = ? ORDER BY id", [lineage_id]
        )
        return [
            PracticeMove(_day(r["from_day"]), date.fromisoformat(r["to_day"]), str(r["moved_at"]))
            for r in rows
        ]

    def saw_until(self, lineage_id: str, day: date) -> None:
        """A test of the lineage read up to ``day``."""
        self.state.execute(
            "UPDATE flow_lineages SET seen_until = ?"
            " WHERE id = ? AND (seen_until IS NULL OR seen_until < ?)",
            [day.isoformat(), lineage_id, day.isoformat()],
        )

    def opened_lockbox(self, lineage_id: str, *, at: str | None = None) -> None:
        """Somebody saw a result of the months kept back. The first time
        stays: everything made later was made knowing it."""
        self.state.execute(
            "UPDATE flow_lineages SET lockbox_opened_at = ?"
            " WHERE id = ? AND lockbox_opened_at IS NULL",
            # to the microsecond, like a version's own time: they are compared
            [at or self._now().isoformat(timespec="microseconds"), lineage_id],
        )

    def keep_copied(self, lineage_id: str, *, looks: int, tries: int) -> None:
        """Remember what was seen of the strategy ``lineage_id`` was copied
        from. Copying again raises the count and never adds it twice."""
        self.state.execute(
            "UPDATE flow_lineages SET copied_looks = MAX(copied_looks, ?),"
            " copied_tries = MAX(copied_tries, ?) WHERE id = ?",
            [looks, tries, lineage_id],
        )

    # ---- what a lineage means ------------------------------------------------

    def add_meaning(self, lineage_id: str, meaning: str) -> None:
        self.state.execute(
            "INSERT OR IGNORE INTO flow_lineage_meanings (lineage_id, meaning, created_at)"
            " VALUES (?, ?, ?)",
            [lineage_id, meaning, self._stamp()],
        )

    def match(
        self, owner_id: str | None, meaning: str, *, looked_only: bool = False
    ) -> Lineage | None:
        """The person's oldest lineage that ever meant ``meaning``. With
        ``looked_only`` just those that were tested with it."""
        looked = f" AND EXISTS (SELECT 1 FROM flow_looks k WHERE k.lineage_id = l.id AND k.meaning = m.meaning AND {_COUNTS})"
        rows = self.state.sql(
            "SELECT l.id FROM flow_lineage_meanings m JOIN flow_lineages l ON l.id = m.lineage_id"
            " WHERE m.meaning = ? AND l.owner_id IS ? AND l.merged_into IS NULL"
            f"{looked if looked_only else ''} ORDER BY l.created_at, l.rowid LIMIT 1",
            [meaning, owner_id],
        )
        return self.get(str(rows[0]["id"])) if rows else None

    def join(self, newer: Lineage, older: Lineage) -> Lineage:
        """Make ``newer`` part of ``older``: its meanings, looks, practice
        end and moves go there, the later practice end stays (its months
        were open to one of them)."""
        if newer.id == older.id:
            return older
        with self.state.transaction():
            # the same look in both: its runs go to the older one's row
            self.state.execute(
                "UPDATE OR IGNORE flow_look_runs SET look_id ="
                " (SELECT o.id FROM flow_looks n JOIN flow_looks o ON o.look_key = n.look_key"
                "   AND o.lineage_id = ? WHERE n.id = flow_look_runs.look_id)"
                " WHERE look_id IN (SELECT n.id FROM flow_looks n JOIN flow_looks o"
                "   ON o.look_key = n.look_key AND o.lineage_id = ? WHERE n.lineage_id = ?)",
                [older.id, older.id, newer.id],
            )
            for table in ("flow_lineage_meanings", "flow_looks"):
                self.state.execute(
                    f"UPDATE OR IGNORE {table} SET lineage_id = ? WHERE lineage_id = ?",
                    [older.id, newer.id],
                )
                self.state.execute(f"DELETE FROM {table} WHERE lineage_id = ?", [newer.id])
            self.state.execute(
                "UPDATE flow_practice_moves SET lineage_id = ? WHERE lineage_id = ?",
                [older.id, newer.id],
            )
            was, end = older.practice_end, newer.practice_end
            # an end no test ever used opened nothing
            if was and end and newer.seen_until is not None and end > was:
                self._log_move(older.id, was, end, None)
                self.state.execute(
                    "UPDATE flow_lineages SET practice_end = ? WHERE id = ?",
                    [end.isoformat(), older.id],
                )
            if newer.seen_until is not None:
                self.saw_until(older.id, newer.seen_until)
            if newer.lockbox_opened_at is not None:
                self.opened_lockbox(older.id, at=newer.lockbox_opened_at)
            self.state.execute(
                "UPDATE flow_lockbox SET lineage_id = ? WHERE lineage_id = ?",
                [older.id, newer.id],
            )
            self.came_from_file(
                older.id,
                checks=max(older.earlier_checks, newer.earlier_checks),
                unknown=older.earlier_unknown or newer.earlier_unknown,
            )
            self.keep_copied(older.id, looks=newer.copied_looks, tries=newer.copied_tries)
            self.state.execute(
                "UPDATE flow_lineages SET merged_into = ? WHERE id = ?", [older.id, newer.id]
            )
            self.state.execute(
                "UPDATE strategy_drafts SET lineage_id = ? WHERE lineage_id = ?",
                [older.id, newer.id],
            )
            return self.get(older.id)

    # ---- looks -----------------------------------------------------------------

    def open_look(
        self,
        lineage_id: str,
        look_key: str,
        *,
        meaning: str,
        kind: str,
        start: date,
        end: date,
        run_key: str | None = None,
    ) -> Look:
        """A test starts: write its look. Opening the same one again adds
        no look, only a run. ``run_key`` is the job, so a job that goes on
        after a restart keeps its run."""
        key = run_key or f"run_{uuid.uuid4().hex[:16]}"
        with self.state.transaction():
            self.state.execute(
                "INSERT OR IGNORE INTO flow_looks (lineage_id, look_key, meaning, kind,"
                " window_start, window_end, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    lineage_id,
                    look_key,
                    meaning,
                    kind,
                    start.isoformat(),
                    end.isoformat(),
                    self._stamp(),
                ],
            )
            look_id = int(
                self.state.sql(
                    "SELECT id FROM flow_looks WHERE lineage_id = ? AND look_key = ?",
                    [lineage_id, look_key],
                )[0]["id"]
            )
            seen = self.state.sql(
                "SELECT 1 FROM flow_look_runs WHERE look_id = ? AND status = 'shown' LIMIT 1",
                [look_id],
            )
            self.state.execute(
                "INSERT INTO flow_look_runs (look_id, run_key, status, started_at)"
                " VALUES (?, ?, 'open', ?) ON CONFLICT (look_id, run_key)"
                " DO UPDATE SET status = 'open', settled_at = NULL WHERE status = 'returned'",
                [look_id, key, self._stamp()],
            )
        return Look(id=look_id, lineage_id=lineage_id, run_key=key, new=not seen)

    def show(
        self,
        look: Look,
        *,
        returns: np.ndarray | None = None,
        per_year: float | None = None,
        fingerprint: str | None = None,
        n_trials: int = 1,
    ) -> bool:
        """The look showed its result. True when somebody had seen it before
        and the data behind it changed since."""
        with self.state.transaction():
            rows = self.state.sql(
                "SELECT lineage_id, data_fingerprint, window_end FROM flow_looks WHERE id = ?",
                [look.id],
            )
            if not rows:  # its person was erased, or it was joined, while it ran
                return False
            row = rows[0]
            before = row["data_fingerprint"]
            changed = bool(not look.new and before and fingerprint and before != fingerprint)
            self.state.execute(
                "UPDATE flow_looks SET data_fingerprint = COALESCE(?, data_fingerprint),"
                " returns = COALESCE(?, returns),"
                " returns_per_year = COALESCE(?, returns_per_year),"
                " n_trials = MAX(n_trials, ?) WHERE id = ?",
                [fingerprint, _pack(returns), per_year, max(1, n_trials), look.id],
            )
            self._settle(look, "shown", changed)
            # the row's lineage: it may have been joined while the test ran
            self.saw_until(str(row["lineage_id"]), date.fromisoformat(str(row["window_end"])[:10]))
        return changed

    def give_back(self, look: Look) -> None:
        """The test ended before it showed a figure. One that scored a trial
        already did show one: the trials can be read while a lab run goes."""
        scored = self.state.sql(
            f"SELECT 1 FROM flow_look_runs r WHERE r.look_id = ? AND r.run_key = ? AND {_SCORED}",
            [look.id, look.run_key],
        )
        self._settle(look, "shown" if scored else "returned", False)

    def _settle(self, look: Look, status: str, changed: bool) -> None:
        self.state.execute(
            "UPDATE flow_look_runs SET status = ?, data_changed = ?, settled_at = ?"
            " WHERE look_id = ? AND run_key = ? AND (status != 'shown' OR ? = 'shown')",
            [status, int(changed), self._stamp(), look.id, look.run_key, status],
        )

    def settle_stopped(self) -> None:
        """Settle runs whose process died: their job ended without them, or
        a run of the shell never came back."""
        now = self._stamp()
        ended = (
            "EXISTS (SELECT 1 FROM jobs j WHERE j.id = r.run_key"
            " AND j.status IN ('succeeded', 'failed', 'cancelled', 'interrupted'))"
        )
        old = (self._now() - _ABANDONED_AFTER).isoformat(timespec="seconds")
        self.state.execute(
            "UPDATE flow_look_runs AS r SET settled_at = ?,"
            f" status = CASE WHEN {_SCORED} THEN 'shown' ELSE 'returned' END"
            f" WHERE r.status = 'open' AND ({ended} OR (r.started_at < ?"
            " AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.id = r.run_key)))",
            [now, old],
        )

    # ---- counts ----------------------------------------------------------------

    def n_looks(self, lineage_id: str) -> int:
        """Distinct results of the lineage somebody saw."""
        return int(
            self.state.sql(
                f"SELECT COUNT(*) FROM flow_looks k WHERE k.lineage_id = ? AND {_COUNTS}",
                [lineage_id],
            )[0][0]
        )

    def n_looks_of(self, owner_id: str | None, *, since: date) -> int:
        """The same over every strategy of a person, from ``since``."""
        return int(
            self.state.sql(
                "SELECT COUNT(*) FROM flow_looks k JOIN flow_lineages l ON l.id = k.lineage_id"
                f" WHERE l.owner_id IS ? AND k.created_at >= ? AND {_COUNTS}",
                [owner_id, since.isoformat()],
            )[0][0]
        )

    def evidence(self, lineage_id: str, *, without: int | None = None) -> LineageEvidence:
        """What the luck bar of the next result needs: every distinct look
        and trial so far but look ``without`` (the one being judged). A copy
        of somebody's strategy starts with the trials its author saw."""
        where = f"k.lineage_id = ? AND k.id IS NOT ? AND {_COUNTS}"
        n = self.state.sql(
            f"SELECT COALESCE(SUM(k.n_trials), 0) FROM flow_looks k WHERE {where}",
            [lineage_id, without],
        )[0][0]
        rows = self.state.sql(
            f"SELECT k.returns, k.returns_per_year FROM flow_looks k WHERE {where}"
            " AND k.returns IS NOT NULL ORDER BY k.id DESC LIMIT ?",
            [lineage_id, without, _MAX_SERIES],
        )
        earlier = self.state.sql(
            "SELECT earlier_checks FROM flow_lineages WHERE id = ?", [lineage_id]
        )
        return LineageEvidence(
            n_before=int(n)
            + (int(earlier[0][0]) if earlier else 0)
            + self.get(lineage_id).copied_tries,
            series=tuple(
                LookSeries(_unpack(r["returns"]), float(r["returns_per_year"] or 252.0))
                for r in rows
            ),
        )


def _pack(returns: np.ndarray | Iterable[float] | None) -> bytes | None:
    if returns is None:
        return None
    return zlib.compress(np.asarray(returns, dtype="<f4").tobytes(), 6)


def _unpack(blob: Any) -> np.ndarray:
    return np.frombuffer(zlib.decompress(bytes(blob)), dtype="<f4").astype(float)


def _day(value: Any) -> date | None:
    return None if value is None else date.fromisoformat(str(value)[:10])


def _text(day: date | None) -> str | None:
    return None if day is None else day.isoformat()
