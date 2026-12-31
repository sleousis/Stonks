"""The lockbox (owner LAB2, P7, REQ-LAB-DATA-12).

Each strategy class has a final holdout window: the last ``[lab.lockbox]
months`` before today (default 12). Lab runs and sweeps never read it, so
a final check can see data nobody tuned on. A request whose window reaches
into it is refused in words, unless it carries ``open_lockbox_reason``:
then only an admin may send it, and ``lab_lockbox_openings`` records the
strategy class, who, why, the window and the job (plus an ``audit_log``
row). The validation window inside a run is unchanged: it stays the
tuning holdout.

Backtests are not lab runs and are not refused here. Backtests and lab runs
of a rule strategy stop at its practice end (:mod:`stonks.app.fair_tests`),
which is never later than the day before this lockbox.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel

from stonks.accounts.audit import AuditLog
from stonks.app.errors import ValidationError
from stonks.app.serialize import UtcText
from stonks.auth.errors import PermissionDenied
from stonks.core.clock import SYSTEM_CLOCK
from stonks.lab.governance import lockbox_start

__all__ = ["LabLockbox", "LockboxOpening", "LockboxOpeningView", "LockboxView"]


@dataclass(frozen=True)
class LockboxOpening:
    """A checked request that may read the lockbox, to record once queued."""

    lockbox_start: date
    reason: str
    opened_by: str


class LockboxOpeningView(BaseModel):
    id: int
    strategy_class: str
    opened_by: str
    reason: str
    lockbox_start: date
    window_start: date
    window_end: date
    job_id: str | None = None
    opened_at: UtcText


class LockboxView(BaseModel):
    """``GET /api/lab/lockbox``."""

    months: int
    #: The first day lab runs never read; null when the lockbox is off.
    start: date | None = None
    openings: list[LockboxOpeningView]


def _today() -> date:
    return SYSTEM_CLOCK.now().date()


class LabLockbox:
    """Over an :class:`~stonks.app.context.AppContext`, or any object with
    ``settings`` and a ``state()`` context manager (the CLI's own)."""

    def __init__(self, context: Any, *, today: Callable[[], date] | None = None) -> None:
        self._ctx = context
        self._today = today or _today

    def _months(self) -> int:
        return int(self._ctx.settings.lab.lockbox.months)

    def today(self) -> date:
        """Today's UTC date on this lockbox's clock."""
        return self._today()

    def start(self) -> date | None:
        """The first day of the lockbox today, ``None`` when it is off."""
        return lockbox_start(self._today(), self._months())

    def check(
        self, *, end: date, reason: str | None, owner_id: str | None
    ) -> LockboxOpening | None:
        """Refuse a window that reaches into the lockbox without a reason
        (422), or with a reason from someone who is not an admin (403).
        Returns the opening to record, or ``None`` when the window ends
        before the lockbox."""
        begin = self.start()
        if begin is None or end < begin:
            return None
        months = self._months()
        if not (reason or "").strip():
            raise ValidationError(
                f"the window reaches into the lockbox, the last {months} months from {begin}, "
                f"which lab runs and sweeps never read: end it before {begin}, or ask an admin "
                "to open the lockbox with a reason"
            )
        actor = self._admin_actor(owner_id)
        return LockboxOpening(lockbox_start=begin, reason=str(reason).strip(), opened_by=actor)

    def _admin_actor(self, owner_id: str | None) -> str:
        if owner_id is None:  # the operator's shell or a service: an admin's own tools
            return "system"
        with self._ctx.state() as state:
            rows = state.sql("SELECT role FROM users WHERE id = ?", [owner_id])
        if not rows or rows[0]["role"] != "admin":
            raise PermissionDenied("only an admin can open the lockbox")
        return f"user:{owner_id}"

    def record(
        self,
        opening: LockboxOpening,
        *,
        strategy_classes: Iterable[str],
        start: date,
        end: date,
        job_id: str | None,
    ) -> None:
        """One ``lab_lockbox_openings`` row per strategy class, and one
        ``audit_log`` row."""
        classes = sorted(set(strategy_classes))
        now = SYSTEM_CLOCK.now().isoformat(timespec="seconds")
        with self._ctx.state() as state, state.transaction():
            for cls in classes:
                state.execute(
                    "INSERT INTO lab_lockbox_openings (strategy_class, opened_by, reason,"
                    " lockbox_start, window_start, window_end, job_id, opened_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        cls,
                        opening.opened_by,
                        opening.reason,
                        opening.lockbox_start.isoformat(),
                        start.isoformat(),
                        end.isoformat(),
                        job_id,
                        now,
                    ],
                )
            AuditLog(state).record(
                opening.opened_by,
                "lab.lockbox_opened",
                "job",
                job_id or "",
                details={
                    "strategy_classes": classes,
                    "reason": opening.reason,
                    "lockbox_start": opening.lockbox_start.isoformat(),
                    "window": [start.isoformat(), end.isoformat()],
                },
            )

    def openings(self, strategy_class: str | None = None) -> list[LockboxOpeningView]:
        """Every opening, newest first, of one class or all."""
        sql = "SELECT * FROM lab_lockbox_openings"
        params: list[Any] = []
        if strategy_class is not None:
            sql += " WHERE strategy_class = ?"
            params.append(strategy_class)
        with self._ctx.state() as state:
            rows = state.sql(sql + " ORDER BY id DESC", params)
        return [LockboxOpeningView.model_validate(dict(r)) for r in rows]
