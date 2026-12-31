"""DeputyPracticeService: the deputy's yearly practice (REQ-OPS-ABS-6), over
:mod:`stonks.production.deputy_practice`.

An admin arranges it on a paper portfolio of their own and reads what came
out. The deputy sees that a practice waits, never which portfolio or whose.
The stop is the real one, on that portfolio alone, and stays on until its
owner resumes it: nothing here lifts a halt.
"""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field

from stonks.accounts import AuditLog, PortfolioRepository
from stonks.accounts.models import NotFound, Role
from stonks.accounts.portfolios import PortfolioArchived, refuse_archived
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.halts import HaltService
from stonks.app.serialize import UtcText
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.production import deputy_practice as practice
from stonks.production.deputy_practice import Practice, PracticeError, PracticeStatus
from stonks.production.live.real_money import portfolio_trades_real_money
from stonks.store.state import SqliteState

HALT_REASON = "The deputy practised stopping this paper portfolio"


class DeputyPracticeState(BaseModel):
    """What the deputy sees: whether a practice waits and how far it is."""

    status: PracticeStatus | None = Field(description="Null while no practice waits.")
    started_at: UtcText | None = None
    seconds: float | None = Field(default=None, description="From the start to the stop.")


class DeputyPracticeView(BaseModel):
    """One practice, for admins."""

    id: int
    status: PracticeStatus
    portfolio_name: str
    arranged_at: UtcText
    stopped_at: UtcText | None
    seconds: float | None = Field(description="From the start to the stop.")
    unclear: str | None = Field(description="What the deputy found unclear. Empty: nothing.")
    finished_at: UtcText | None


class DeputyPracticesView(BaseModel):
    items: list[DeputyPracticeView]


class ArrangePracticeRequest(BaseModel):
    portfolio_id: str = Field(min_length=1, max_length=64, description="Your paper portfolio.")


class FinishPracticeRequest(BaseModel):
    unclear: str = Field(
        default="", max_length=2000, description="What was unclear. Empty: nothing was."
    )


class DeputyPracticeService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    # ---- the admin ---------------------------------------------------------------------

    def list(self, who: Principal) -> DeputyPracticesView:
        require(who, Permission.OPERATIONS_RUN)
        with self._ctx.state() as state:
            return self._views(state)

    def arrange(
        self, who: Principal, request: ArrangePracticeRequest, *, ip: str | None = None
    ) -> DeputyPracticesView:
        require(who, Permission.OPERATIONS_RUN)
        with self._ctx.state() as state, state.transaction():
            try:
                book = PortfolioRepository(state).get(who.scope, request.portfolio_id)
                refuse_archived(book)
            except NotFound as exc:
                raise NotFoundError(str(exc)) from exc
            except PortfolioArchived as exc:
                raise ConflictError(str(exc)) from exc
            self._paper_only(state, book.id)
            made = self._do(
                lambda: practice.arrange(state, book.id, actor=who.actor, now=SYSTEM_CLOCK.now())
            )
            self._audit(state, who, "arrange", made, ip)
            return self._views(state)

    def call_off(self, who: Principal, *, ip: str | None = None) -> DeputyPracticesView:
        require(who, Permission.OPERATIONS_RUN)
        with self._ctx.state() as state, state.transaction():
            ended = self._do(lambda: practice.call_off(state, now=SYSTEM_CLOCK.now()))
            self._audit(state, who, "call_off", ended, ip)
            return self._views(state)

    # ---- the deputy --------------------------------------------------------------------

    def current(self, who: Principal) -> DeputyPracticeState:
        self._deputy(who, Permission.READ)
        with self._ctx.state() as state:
            return self._state(practice.open_practice(state))

    def start(self, who: Principal, *, ip: str | None = None) -> DeputyPracticeState:
        self._deputy(who, Permission.TRADING_STOP)
        with self._ctx.state() as state, state.transaction():
            now = SYSTEM_CLOCK.now()
            begun = self._do(lambda: practice.start(state, actor=who.actor, now=now))
            self._audit(state, who, "start", begun, ip)
        return self._state(begun)

    def stop(self, who: Principal, *, ip: str | None = None) -> DeputyPracticeState:
        """Stop the practice's paper portfolio, and no other."""
        self._deputy(who, Permission.TRADING_STOP)
        with self._ctx.state() as state:
            waiting = practice.open_practice(state)
            if waiting is None or waiting.status != "started" or waiting.deputy != who.actor:
                raise ConflictError("start the practice first")
            self._paper_only(state, waiting.portfolio_id)
        halt = HaltService(self._ctx).engage_practice(
            who, waiting.portfolio_id, reason=HALT_REASON, ip=ip
        )
        with self._ctx.state() as state, state.transaction():
            now = SYSTEM_CLOCK.now()
            stopped = self._do(
                lambda: practice.record_stop(state, halt.id, actor=who.actor, now=now)
            )
            self._audit(state, who, "stop", stopped, ip)
        return self._state(stopped)

    def finish(
        self, who: Principal, request: FinishPracticeRequest, *, ip: str | None = None
    ) -> DeputyPracticeState:
        self._deputy(who, Permission.TRADING_STOP)
        with self._ctx.state() as state, state.transaction():
            now = SYSTEM_CLOCK.now()
            done = self._do(
                lambda: practice.finish(state, request.unclear, actor=who.actor, now=now)
            )
            self._audit(state, who, "finish", done, ip)
        return self._state(done)

    # ---- helpers -----------------------------------------------------------------------

    @staticmethod
    def _deputy(who: Principal, permission: Permission) -> None:
        require(who, permission)
        if who.role is not Role.DEPUTY:
            raise PermissionDenied("the practice is for the deputy")

    @staticmethod
    def _do(step: Callable[[], Practice]) -> Practice:
        try:
            return step()
        except PracticeError as exc:
            raise ConflictError(str(exc)) from exc

    def _paper_only(self, state: SqliteState, portfolio_id: str) -> None:
        if portfolio_trades_real_money(state, self._ctx.settings, portfolio_id):
            raise ValidationError(
                "this portfolio trades real money. A practice needs a paper portfolio"
            )

    @staticmethod
    def _audit(
        state: SqliteState, who: Principal, step: str, found: Practice, ip: str | None
    ) -> None:
        AuditLog(state).record(
            who.actor,
            f"deputy_practice.{step}",
            "deputy_practice",
            str(found.id),
            portfolio_id=found.portfolio_id,
            details={"seconds": found.seconds} if step == "stop" else None,
            ip=ip,
        )

    @staticmethod
    def _state(found: Practice | None) -> DeputyPracticeState:
        if found is None:
            return DeputyPracticeState(status=None)
        return DeputyPracticeState(
            status=found.status, started_at=found.started_at, seconds=found.seconds
        )

    @staticmethod
    def _views(state: SqliteState) -> DeputyPracticesView:
        names = {r["id"]: r["name"] for r in state.sql("SELECT id, name FROM portfolios")}
        return DeputyPracticesView(
            items=[
                DeputyPracticeView(
                    id=p.id,
                    status=p.status,
                    portfolio_name=str(names.get(p.portfolio_id) or p.portfolio_id),
                    arranged_at=p.arranged_at,
                    stopped_at=p.stopped_at,
                    seconds=p.seconds,
                    unclear=p.unclear,
                    finished_at=p.finished_at,
                )
                for p in practice.list_practices(state)
            ]
        )
