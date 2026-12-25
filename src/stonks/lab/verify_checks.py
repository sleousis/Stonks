"""Stored lab verify checks (REQ-LAB-STATE-3, REQ-LAB-REPRO-7).

Every report a verify run produces is kept in ``lab_verify_checks``
(state migration 149), so the console can show the last check of a run
and label a result stale: a later verify found that its score moved, or
that the data or the universe under it changed. The latest check decides:
a newer check that found the same result again clears the label.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK

__all__ = ["VerifyCheck", "VerifyCheckStore"]


@dataclass(frozen=True)
class VerifyCheck:
    """One stored check of one result."""

    id: int
    target: str
    kind: str
    run_id: str | None
    checked_at: str
    moved: bool
    stale: bool
    stored_score: float | None
    current_score: float | None
    report: dict[str, Any]
    checked_by: str | None

    @classmethod
    def from_row(cls, row: Any) -> VerifyCheck:
        return cls(
            id=int(row["id"]),
            target=str(row["target"]),
            kind=str(row["kind"]),
            run_id=row["run_id"],
            checked_at=str(row["checked_at"]),
            moved=bool(row["moved"]),
            stale=bool(row["stale"]),
            stored_score=row["stored_score"],
            current_score=row["current_score"],
            report=json.loads(row["report_json"] or "{}"),
            checked_by=row["checked_by"],
        )


class VerifyCheckStore:
    def __init__(self, state: Any) -> None:
        self._state = state

    def record(
        self,
        reports: Iterable[Mapping[str, Any]],
        *,
        checked_by: str | None = None,
        now: datetime | None = None,
    ) -> int:
        """Keep each report (a ``VerifyReport.as_dict()``); the rows written."""
        at = (now or SYSTEM_CLOCK.now()).astimezone(UTC).isoformat(timespec="seconds")
        rows = [
            (
                str(r["target"]),
                str(r["kind"]),
                r.get("run_id"),
                at,
                int(bool(r.get("moved"))),
                int(bool(r.get("stale"))),
                _finite(r.get("stored_score")),
                _finite(r.get("current_score")),
                json.dumps(dict(r), default=str, allow_nan=False, sort_keys=True),
                checked_by,
            )
            for r in (_json_safe(dict(r)) for r in reports)
        ]
        if not rows:
            return 0
        with self._state.transaction():
            self._state.con.executemany(
                "INSERT INTO lab_verify_checks (target, kind, run_id, checked_at, moved, stale,"
                " stored_score, current_score, report_json, checked_by)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def latest_for_runs(self, run_ids: Iterable[str]) -> dict[str, VerifyCheck]:
        """The newest check of each run in ``run_ids`` that has one."""
        ids = sorted({str(r) for r in run_ids})
        if not ids:
            return {}
        out: dict[str, VerifyCheck] = {}
        for i in range(0, len(ids), 500):  # under SQLite's parameter limit
            chunk = ids[i : i + 500]
            marks = ",".join("?" for _ in chunk)
            rows = self._state.sql(
                "SELECT c.* FROM lab_verify_checks c"
                f" WHERE c.run_id IN ({marks}) AND c.id = ("
                "  SELECT MAX(d.id) FROM lab_verify_checks d WHERE d.run_id = c.run_id)",
                chunk,
            )
            out.update({str(r["run_id"]): VerifyCheck.from_row(r) for r in rows})
        return out

    def recent(self, *, target: str | None = None, limit: int = 50) -> list[VerifyCheck]:
        """The newest checks first, of one target (a run or strategy id, or
        the run behind it) when given."""
        if target:
            rows = self._state.sql(
                "SELECT * FROM lab_verify_checks WHERE target = ? OR run_id = ?"
                " ORDER BY id DESC LIMIT ?",
                [target, target, limit],
            )
        else:
            rows = self._state.sql(
                "SELECT * FROM lab_verify_checks ORDER BY id DESC LIMIT ?", [limit]
            )
        return [VerifyCheck.from_row(r) for r in rows]


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _json_safe(report: dict[str, Any]) -> dict[str, Any]:
    """The report with non-finite scores as ``None`` (JSON has no NaN)."""
    for key in ("stored_score", "current_score", "score_delta"):
        if key in report:
            report[key] = _finite(report[key])
    return report
