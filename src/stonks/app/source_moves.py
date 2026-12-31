"""Moving a ticker's daily prices to another source for good
(REQ-DATA-LOSS-6), over :mod:`stonks.ingest.source_moves`. Admins only, each
step with a reason and an audit row.

Asking for a move compares the new source with the stored prices first. It
starts at once when they agree. When they do not, it is held until an admin
approves or refuses it."""

from __future__ import annotations

from datetime import date

import requests
from pydantic import BaseModel, ConfigDict, Field, field_validator

from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, UpstreamError, ValidationError
from stonks.app.serialize import UtcText
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.ingest.redact import format_exception
from stonks.ingest.source_moves import (
    Decision,
    MoveError,
    MoveStatus,
    compare_with_source,
    decide_move,
    get_move,
    list_moves,
    open_move,
    record_move,
)
from stonks.ingest.sources.base import DataSourceError
from stonks.ingest.sources.registry import DEFAULT_SOURCE_ID, SOURCE_IDS

TARGET_KIND = "source_move"
_TICKER = r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,39}$"


class SourceMoveView(BaseModel):
    """One move and what the comparison before it found."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticker: str
    from_source: str
    to_source: str
    status: MoveStatus = Field(
        description="held: waits for an admin. active: the new source serves the ticker."
    )
    sessions: int = Field(description="Shared sessions compared. A move needs 60.")
    differing: int = Field(description="Sessions whose close differs by over 0.5 percent.")
    worst_gap: float | None = Field(description="The largest difference, 0.01 is 1 percent.")
    worst_day: date | None
    detail: str
    reason: str
    requested_by: str
    requested_at: UtcText
    decided_by: str | None
    decided_at: UtcText | None
    decide_reason: str | None


class _Reason(BaseModel):
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _stripped(cls, value: str) -> str:
        text = value.strip()
        if len(text) < 3:
            raise ValueError("say why in a few words")
        return text


class SourceMoveRequest(_Reason):
    ticker: str = Field(pattern=_TICKER)
    to_source: str = Field(max_length=32)
    from_source: str = Field(default=DEFAULT_SOURCE_ID, max_length=32)


class SourceMoveDecision(_Reason):
    decision: Decision = Field(
        description="approve or refuse a held move, or end an active one: the ticker then"
        " goes back to its old source."
    )


class SourceMoveService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def list(self, who: Principal) -> list[SourceMoveView]:
        require(who, Permission.OPERATIONS_RUN)
        with self._ctx.state() as state:
            return [SourceMoveView.model_validate(m) for m in list_moves(state)]

    def request(
        self, who: Principal, request: SourceMoveRequest, *, ip: str | None = None
    ) -> SourceMoveView:
        require(who, Permission.OPERATIONS_RUN)
        for source_id in (request.from_source, request.to_source):
            if source_id not in SOURCE_IDS:
                raise ValidationError(
                    f"unknown source {source_id!r}; choose one of {list(SOURCE_IDS)}"
                )
        if request.from_source == request.to_source:
            raise ValidationError("the new source must be another one")
        with self._ctx.state() as state:
            if (before := open_move(state, request.ticker)) is not None:
                raise ConflictError(
                    f"{request.ticker} already has a move to {before.to_source}"
                    f" ({before.status}, number {before.id})"
                )
        source = self._ctx.build_source(request.to_source)
        now = SYSTEM_CLOCK.now()
        try:
            with self._ctx.lake() as lake:
                found = compare_with_source(lake, source, request.ticker, now.date())
        except MoveError as exc:
            raise ValidationError(str(exc)) from exc
        except (DataSourceError, requests.RequestException, NotImplementedError) as exc:
            raise UpstreamError(
                f"{request.to_source} gave no prices for {request.ticker}, so nothing moved:"
                f" {format_exception(exc)}"
            ) from exc
        with self._ctx.state() as state, state.transaction():
            try:
                move = record_move(
                    state,
                    request.ticker,
                    request.from_source,
                    request.to_source,
                    found,
                    actor=who.actor,
                    reason=request.reason,
                    now=now,
                )
            except MoveError as exc:
                raise ConflictError(str(exc)) from exc
            AuditLog(state).record(
                who.actor,
                f"source_move.{'started' if move.status == 'active' else 'held'}",
                TARGET_KIND,
                str(move.id),
                details={
                    "ticker": move.ticker,
                    "from": move.from_source,
                    "to": move.to_source,
                    "found": move.detail,
                    "reason": request.reason,
                },
                ip=ip,
            )
        return SourceMoveView.model_validate(move)

    def decide(
        self,
        who: Principal,
        move_id: int,
        request: SourceMoveDecision,
        *,
        ip: str | None = None,
    ) -> SourceMoveView:
        require(who, Permission.OPERATIONS_RUN)
        with self._ctx.state() as state, state.transaction():
            if get_move(state, move_id) is None:
                raise NotFoundError(f"no source move {move_id}")
            try:
                move = decide_move(
                    state,
                    move_id,
                    request.decision,
                    actor=who.actor,
                    reason=request.reason,
                    now=SYSTEM_CLOCK.now(),
                )
            except MoveError as exc:
                raise ConflictError(str(exc)) from exc
            AuditLog(state).record(
                who.actor,
                f"source_move.{request.decision}",
                TARGET_KIND,
                str(move.id),
                details={"ticker": move.ticker, "reason": request.reason},
                ip=ip,
            )
        return SourceMoveView.model_validate(move)
