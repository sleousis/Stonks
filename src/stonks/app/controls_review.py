"""ControlsReviewService: the quarterly controls review for admins (owner
decision PORT8, REQ-PORT-PRE-12), over :mod:`stonks.production.controls_review`.

Reading the checklist needs ``settings.read`` and signing it off
``operations.run`` (both admin). Signing writes a ``controls_reviews`` row
and an ``audit_log`` row. Nothing blocks when a review is late.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field

from stonks.accounts import AuditLog, Scope
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.serialize import UtcText
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.production.controls_review import (
    Checklist,
    build_checklist,
    quarter_of,
    sign_off,
)

Who = Principal | Scope


class LimitLineView(BaseModel):
    key: str
    label: str
    value: Any
    default: Any
    updated_at: UtcText | None = None
    updated_by: str | None = None
    reason: str | None = None


class TripLineView(BaseModel):
    id: int
    kind: str
    scope: str
    target: str
    tripped_at: UtcText
    cleared_at: UtcText | None = None


class DrillLineView(BaseModel):
    ran_at: UtcText
    ran_by: str
    passed: bool


class RestoreLineView(BaseModel):
    """The newest restore test (REQ-OPS-XC-11, REQ-OPS-BAK-12)."""

    ran_at: UtcText
    ok: bool
    source: str = Field(description="offsite (the bucket) or local (the newest local backup)")
    duration_seconds: float
    within_rto: bool


class SoakLineView(BaseModel):
    """One real-money portfolio's soak summary over the quarter."""

    portfolio_id: str
    name: str
    days_observed: int
    orders: int
    rejected: int
    unknown: int
    findings: list[str]


class SignOffView(BaseModel):
    id: int
    quarter: str
    signed_off_by: str
    signed_off_at: UtcText
    notes: str


class ControlsReviewView(BaseModel):
    """One quarter's controls review: what to check and whether it was signed off."""

    quarter: str = Field(description="e.g. 2026-Q4")
    starts: date
    ends: date
    risk_enabled: bool
    limits: list[LimitLineView]
    trips: list[TripLineView]
    last_drill: DrillLineView | None = None
    drill_current: bool = Field(
        description="A kill switch drill passed within about a quarter of the quarter's end."
    )
    last_restore: RestoreLineView | None = None
    restore_current: bool = Field(
        description="A restore test passed within about a quarter of the quarter's end."
    )
    live_books: list[SoakLineView] = Field(
        description="The soak summary of each portfolio that trades real money."
    )
    signed_off: SignOffView | None = None
    #: The quarter is over or under way and not signed off. Nothing blocks.
    due: bool

    @classmethod
    def of(cls, c: Checklist, today: date) -> ControlsReviewView:
        return cls(
            quarter=c.quarter,
            starts=c.starts,
            ends=c.ends,
            risk_enabled=c.risk_enabled,
            limits=[LimitLineView(**vars(x)) for x in c.limits],
            trips=[TripLineView(**vars(x)) for x in c.trips],
            last_drill=DrillLineView(**vars(c.last_drill)) if c.last_drill else None,
            drill_current=c.drill_current,
            last_restore=RestoreLineView(**vars(c.last_restore)) if c.last_restore else None,
            restore_current=c.restore_current,
            live_books=[SoakLineView(**vars(x)) for x in c.live_books],
            signed_off=SignOffView(**vars(c.signed_off)) if c.signed_off else None,
            due=c.signed_off is None and c.starts <= today,
        )


class SignOffRequest(BaseModel):
    quarter: str | None = Field(default=None, description="Default: the current quarter.")
    notes: str = Field(default="", max_length=2000)


def _today() -> date:
    return datetime.now(UTC).date()


def _actor(who: Who, permission: Permission) -> str:
    if isinstance(who, Principal):
        require(who, permission)
        return who.actor
    if not who.is_service and who.role != "admin":
        raise PermissionDenied(f"{permission.value} is not allowed for this caller")
    return who.actor


class ControlsReviewService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def get(self, who: Who, quarter: str | None = None) -> ControlsReviewView:
        _actor(who, Permission.SETTINGS_READ)
        today = _today()
        with self._ctx.state() as state:
            checklist = self._checklist(state, quarter or quarter_of(today))
        return ControlsReviewView.of(checklist, today)

    def sign_off(
        self, who: Who, request: SignOffRequest, *, ip: str | None = None
    ) -> ControlsReviewView:
        actor = _actor(who, Permission.OPERATIONS_RUN)
        today = _today()
        quarter = request.quarter or quarter_of(today)
        with self._ctx.state() as state:
            checklist = self._checklist(state, quarter)
            if checklist.starts > today:
                raise ValidationError(f"{quarter} has not started yet")
            with state.transaction():
                done = sign_off(state, checklist, actor=actor, notes=request.notes)
                AuditLog(state).record(
                    actor,
                    "controls_review.sign_off",
                    "controls_review",
                    quarter,
                    details={"review_id": done.id, "notes": request.notes},
                    ip=ip,
                )
            checklist = self._checklist(state, quarter)
        return ControlsReviewView.of(checklist, today)

    def _checklist(self, state: Any, quarter: str) -> Checklist:
        try:
            return build_checklist(state, self._ctx.base_settings, quarter)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
