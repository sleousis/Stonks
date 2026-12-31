"""HaltService: the kill switch and risk halts for the CLI, the API and MCP
(roadmap 12.6, BL-28; design section 9).

The kill switch is a ``risk_halts`` row of kind ``kill`` at one of three
scopes:

- ``global``: every portfolio. Admins and the deputy, who can press it and
  never lift it (REQ-OPS-ABS-2);
- ``user``: every portfolio of the caller;
- ``portfolio``: one portfolio the caller owns.

It stops every new order (``halt = all``), or only buys when ``buys_only``
is set so sells and exits still go through (``flatten`` is the deprecated
name of that option: it never closed a position). The tick's ``risk_halts``
gate enforces it. Engaging stop-all over an open buys-only switch escalates
it (never the other way round). Engaging also cancels the orders a
portfolio still has working at an external broker (all of them, or only
buys with ``buys_only``) through the broker interface (``execution.cancel``); a
failed cancel is logged and never undoes the halt. While the gateway is
down the cancels that could not be sent show on the halt
(``cancels_pending``) and the ``halt_cancels`` job sends them when the
gateway answers again (``production.halt_cancels``, REQ-EXEC-HALT-10).
Parent orders Stonks works in slices stop at once, with what they filled
(REQ-EXEC-ALGO-10). Each portfolio's route (the system broker of the
default portfolio, or the portfolio's own broker connection) is opened and
cancelled on its own worker, so one route that does not answer never holds
the others back: after :data:`ROUTE_SECONDS` its working orders are queued
for the ``halt_cancels`` job (REQ-LEAD-BRK-8). Engaging writes the state
store only and never opens the lake, so it works while the lake, the lab,
the data vendor and the model server are down (REQ-QUAL-RES-11,
REQ-PORT-HALT-25). Every log line
of a halt action carries its ``run_id`` (REQ-PORT-CC-5). Pending order drafts
are held, not cancelled, and resume gives them back the time they had left
(REQ-UX-SAFE-4). Engaging, resuming and clearing each write an ``audit_log``
row; resuming and clearing also write the ``risk_reset`` row in
``status_changes``, and tell the people the trip told
(``production.halt_notices``, REQ-NOTIF-TRADE-9). Resuming the kill switch needs a reason, and runs the
resume checks of roadmap 23.15 first (``production.resume_checks``): a
failed check refuses the resume unless ``override_checks`` is set, and the
audit row keeps them. When the switch covers a book that trades real money
(``production.live.real_money``) the resume also needs the typed
confirmation :data:`RESUME_PHRASE` and a fresh second factor; a paper-only
resume needs neither (owner decision PORT3, REQ-PORT-HALT-10). Other halts
(the circuit breaker, the operational halt) are cleared with a reason by
the portfolio owner, or an admin for global ones; on a real-money book that
also needs a fresh second factor (PORT4, REQ-PORT-HALT-19). A halt a
restore opened on a book at a broker (``production.restore_halts``,
REQ-OPS-BAK-18) is seen and cleared by an admin, and only once a
reconcile since the restore passed and no older ticket waits to be sent.

A trader can also stop one strategy in their own portfolios
(``production.strategy_stops``, PORT5): its new orders stop there and its
exits go on. Stopping a strategy for everyone stays the admin registry
action.

Other users' portfolios and halts read as missing (404), never forbidden.
"""

from __future__ import annotations

import contextvars
import functools
import json
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stonks.accounts import NotFound, Role, Scope, owned_portfolio
from stonks.accounts.audit import AuditLog
from stonks.app.action_source import VIA_SOURCE, ActionSource
from stonks.app.context import AppContext
from stonks.app.deprecation import NotesDeprecatedFields
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.serialize import UtcText
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.logging import get_logger, log_context, new_run_id
from stonks.production.halt_cancels import (
    CANCEL_ACTION,
    FIRST_CANCEL_SECONDS,
    CancelOutcome,
    CancelTrail,
    cancel_outcomes,
    pending_for,
)
from stonks.production.halt_notices import notify_cleared
from stonks.production.halts import (
    Halt,
    HaltError,
    HaltKind,
    clear_halt,
    covered_portfolios,
    escalate_halt,
    get_halt,
    list_halts,
    notify_trip,
    trip_halt,
)
from stonks.production.live.real_money import any_real_money, portfolio_trades_real_money
from stonks.production.strategy_stops import (
    StrategyStop,
    StrategyStopError,
    get_stop,
    list_stops,
    resume_strategy,
    stop_strategy,
)
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.execution.cancel import CancelSummary
    from stonks.production.resume_checks import ResumeCheck

_log = get_logger("stonks.app.halts")

#: What a person types to resume trading after the kill switch.
RESUME_PHRASE = "RESUME TRADING"

KillScope = Literal["global", "user", "portfolio"]


# ---- requests and views ----------------------------------------------------------------


class KillSwitchRequest(NotesDeprecatedFields):
    model_config = ConfigDict(extra="forbid")

    scope: KillScope
    #: Required with ``scope = "portfolio"``; a portfolio you own.
    portfolio_id: str | None = Field(default=None, max_length=64)
    buys_only: bool = Field(
        default=False,
        description="stop buys only: sells and exits still go through, no position is closed",
    )
    flatten: bool | None = Field(
        default=None,
        deprecated=True,
        description="deprecated name of buys_only (it never closed a position)",
    )
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="before")
    @classmethod
    def _flatten_alias(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("flatten"):
            return {**data, "buys_only": True}
        return data


class ResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Must be exactly ``RESUME TRADING`` when the switch covers a book that
    #: trades real money; ignored on paper.
    confirmation: str = Field(default="", max_length=64)
    reason: str = Field(min_length=1, max_length=500)
    #: Resume although a resume check failed. Audited with the checks.
    override_checks: bool = False


class ResumeCheckView(BaseModel):
    name: str
    #: ``null``: unknown, shown and not blocking.
    passed: bool | None
    detail: str
    portfolio_id: str | None = None


class ResumeChecksView(BaseModel):
    """What is checked before a kill switch resume (roadmap 23.15): per
    portfolio at a real broker, the gateway, the last reconcile, the
    account and the equity cover of the largest position."""

    halt_id: int
    #: No check failed (unknown ones do not block).
    passed: bool
    checks: list[ResumeCheckView]


class ClearHaltRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)


#: Where a halt was turned on or off, for "Stopped in Telegram" (REQ-UX-XAREA-3).
HaltSource = ActionSource

_VIA_SOURCE = VIA_SOURCE


class HaltCancelView(BaseModel):
    """What became of one broker order Stop trading set out to cancel."""

    client_id: str
    portfolio_id: str
    ticker: str | None
    side: Literal["buy", "sell"] | None
    quantity: float | None
    #: ``waiting``: the cancel is on its way. ``sent``: the broker took it and
    #: has not confirmed it. ``confirmed``: the order no longer works at the
    #: broker. ``filled``: it filled first. ``failed``: see ``next_step``.
    status: Literal["waiting", "sent", "confirmed", "filled", "failed"]
    #: After a failure: ``again`` (Stonks tries again every few minutes) or
    #: ``by_hand`` (cancel it at your broker).
    next_step: Literal["again", "by_hand"] | None
    #: When this result came.
    at: UtcText

    @classmethod
    def of(cls, o: CancelOutcome) -> HaltCancelView:
        return cls.model_validate(o, from_attributes=True)


class HaltView(BaseModel):
    id: int
    kind: HaltKind
    scope: KillScope
    user_id: str | None
    portfolio_id: str | None
    #: ``all``: no new orders; ``buys``: sells and exits still go through.
    halt: Literal["buys", "all"]
    reason: str
    tripped_by: str
    tripped_at: UtcText
    #: The first day it no longer applies; null until cleared.
    expires_on: date | None
    cleared_at: UtcText | None
    cleared_by: str | None
    clear_reason: str | None
    #: In force today.
    active: bool
    #: In force and covering a portfolio that trades real money: a resume
    #: needs the typed words and a fresh second factor, a clear needs a fresh
    #: second factor. False once the halt no longer applies.
    real_money: bool = False
    #: Where it was turned on: the console, Telegram, the command line, an
    #: API token, the assistant, or Stonks itself (a breaker, a health check).
    #: Null when no record says.
    source: HaltSource | None = None
    #: Where it was resumed or cleared, once it was.
    cleared_source: HaltSource | None = None
    #: Your orders at a broker whose cancel could not be sent (the gateway
    #: was down). Stonks sends them when the gateway answers again. Empty
    #: once the halt ends.
    cancels_pending: list[str] = Field(default_factory=list)
    #: Each of your orders Stop trading set out to cancel at a broker, with
    #: its result so far. Empty once the halt ends.
    cancels: list[HaltCancelView] = Field(default_factory=list)
    #: How many orders in other people's portfolios are not cancelled, for
    #: someone who can stop them all. A number only: their orders are private.
    cancels_failed_elsewhere: int = 0

    @classmethod
    def of(
        cls,
        h: Halt,
        today: date,
        *,
        real_money: bool = False,
        source: HaltSource | None = None,
        cleared_source: HaltSource | None = None,
        cancels_pending: list[str] | None = None,
        cancels: list[HaltCancelView] | None = None,
        cancels_failed_elsewhere: int = 0,
    ) -> HaltView:
        return cls(
            id=h.id,
            kind=h.kind,
            scope=h.scope,
            user_id=h.user_id,
            portfolio_id=h.portfolio_id,
            halt=h.halt,
            reason=h.reason,
            tripped_by=h.tripped_by,
            tripped_at=h.tripped_at,
            expires_on=h.expires_on,
            cleared_at=h.cleared_at,
            cleared_by=h.cleared_by,
            clear_reason=h.clear_reason,
            active=h.active_on(today),
            real_money=real_money,
            source=source,
            cleared_source=cleared_source,
            cancels_pending=list(cancels_pending or []),
            cancels=list(cancels or []),
            cancels_failed_elsewhere=cancels_failed_elsewhere,
        )

    def not_cancelled(self) -> str:
        """What Stop trading could not cancel at a broker, in a sentence for
        a plain-text reply (the command line, Telegram). Empty: nothing."""
        failed = [c for c in self.cancels if c.status == "failed"]
        n = len(failed) + self.cancels_failed_elsewhere
        if not n:
            return ""
        orders, it = ("1 order", "it") if n == 1 else (f"{n} orders", "them")
        said = f"{orders} at a broker {'is' if n == 1 else 'are'} NOT cancelled."
        if n == len(failed) and all(c.next_step == "by_hand" for c in failed):
            return f"{said} Cancel {it} at the broker."
        return (
            f"{said} Stonks tries again every few minutes. To be sure now, cancel"
            f" {it} at the broker."
        )


class StrategyStopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(min_length=1, max_length=200)
    #: One portfolio you own; empty: every portfolio of yours that follows it.
    portfolio_id: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=1, max_length=500)


class StrategyStopView(BaseModel):
    id: int
    portfolio_id: str
    strategy_id: str
    user_id: str
    reason: str
    stopped_by: str
    stopped_at: UtcText
    cleared_at: UtcText | None
    cleared_by: str | None
    clear_reason: str | None
    #: Still stopped.
    active: bool
    #: The portfolio trades real money: a resume needs a fresh second factor.
    real_money: bool = False

    @classmethod
    def of(cls, s: StrategyStop, *, real_money: bool = False) -> StrategyStopView:
        return cls(
            id=s.id,
            portfolio_id=s.portfolio_id,
            strategy_id=s.strategy_id,
            user_id=s.user_id,
            reason=s.reason,
            stopped_by=s.stopped_by,
            stopped_at=s.stopped_at,
            cleared_at=s.cleared_at,
            cleared_by=s.cleared_by,
            clear_reason=s.clear_reason,
            active=s.active,
            real_money=real_money,
        )


def _today() -> date:
    return datetime.now(UTC).date()


#: The caller: a :class:`Principal` (API, MCP) or a bare :class:`Scope`
#: (the CLI and in-process services).
Who = Scope | Principal


def _scope(who: Who) -> Scope:
    return who.scope if isinstance(who, Principal) else who


def _source(who: Who) -> HaltSource:
    """Where a halt action came from: a principal's channel, or for a bare
    scope the command line (people) or Stonks itself (services)."""
    if isinstance(who, Principal):
        return _VIA_SOURCE.get(who.via, "system")
    return "system" if who.is_service else "cli"


def _sources(state: SqliteState, halt: Halt) -> tuple[HaltSource | None, HaltSource | None]:
    """``(turned on, turned off)`` sources from the halt's audit rows. A
    halt a service opened without one (a breaker, a health check) is
    ``system``."""
    rows = state.sql(
        "SELECT action, details_json FROM audit_log WHERE target_kind = 'risk_halt'"
        " AND target_id = ? ORDER BY id",
        [str(halt.id)],
    )
    on: HaltSource | None = None
    off: HaltSource | None = None
    for row in rows:
        try:
            via = json.loads(row["details_json"] or "{}").get("via")
        except ValueError:
            via = None
        if via not in _VIA_SOURCE.values():
            continue
        if row["action"] in ("kill_switch.engage", "kill_switch.escalate"):
            on = via
        else:
            off = via
    if on is None and halt.tripped_by.startswith("service:"):
        on = "system"
    if off is None and (halt.cleared_by or "").startswith("service:"):
        off = "system"
    if off is None and halt.cleared_by == "system":
        off = "system"
    return on, off


def _is_admin(scope: Scope) -> bool:
    return scope.is_service or scope.role == Role.ADMIN


#: The broker a portfolio trades at, or ``None`` when it has none with
#: working orders (simulated books fill inside the tick).
BrokerLookup = Callable[[str], object | None]

#: How long the kill switch waits for all routes together before it queues
#: the working orders of a route that has not answered (REQ-LEAD-BRK-8).
ROUTE_SECONDS = 30.0
#: The most portfolios cancelled side by side. High on purpose: several
#: portfolios at one silent broker must not hold every worker.
ROUTE_WORKERS = 32
#: How long the press waits, once the results are in, for the brokers to be
#: closed, so the next caller finds their gateway session given back.
CLOSE_SECONDS = 5.0


def settings_brokers(context: AppContext) -> BrokerLookup:
    """The broker of each portfolio as manual orders open it
    (:func:`~stonks.production.portfolio_broker.open_api_broker`): the
    system broker of the default portfolio, or the linked account. A gateway
    that is down is tried once, so a dead one never holds the press, nor the
    cancels of the next portfolio. The ``halt_cancels`` job tries it again."""

    def lookup(portfolio_id: str) -> object | None:
        from stonks.production.portfolio_broker import open_api_broker

        return open_api_broker(context.settings, portfolio_id, one_try=True)

    return lookup


@contextmanager
def _closed_together() -> Iterator[list[object]]:
    """The brokers one run opens, closed after its last portfolio. Those on
    one gateway share its session, and IBKR may refuse an id that comes back
    at once."""
    from stonks.execution.brokers.base import close_broker

    opened: list[object] = []
    try:
        yield opened
    finally:
        for broker in reversed(opened):
            close_broker(broker)


class _Press:
    """What the workers of one press share."""

    def __init__(self, pressed: float) -> None:
        self._pressed = pressed
        self._lock = threading.Lock()
        #: Seconds from the press to the first answer of any broker.
        self.first: float | None = None
        #: The press has moved on. A worker still busy starts nothing new.
        self.over = threading.Event()

    def answered(self) -> None:
        with self._lock:
            if self.first is None:
                self.first = time.monotonic() - self._pressed


@dataclass
class _Route:
    """One portfolio's worker and what it found, set before ``done``.
    ``summary`` stays ``None`` when there is nothing to record, and
    ``broke`` says the worker could not tell."""

    portfolio_id: str
    done: threading.Event
    summary: CancelSummary | None = None
    broke: bool = False
    closed: Future[None] | None = None


def _logged_run[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Run a halt action inside its own ``run_id`` log context, so every
    line it writes, from any module, carries it (REQ-PORT-CC-5)."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with log_context(run_id=new_run_id("halt")):
            return fn(*args, **kwargs)

    return wrapper


def _check(who: Who, permission: Permission, allowed: bool, message: str) -> None:
    """A principal needs ``permission`` (role *and* credential scope); a bare
    scope (CLI, services) needs ``allowed``. Refusals are 403."""
    if isinstance(who, Principal):
        require(who, permission)
    elif not allowed:
        raise PermissionDenied(message)


class HaltService:
    def __init__(
        self,
        context: AppContext,
        *,
        brokers: BrokerLookup | None = None,
        route_seconds: float = ROUTE_SECONDS,
    ) -> None:
        self._context = context
        self._brokers = brokers or settings_brokers(context)
        self._route_seconds = route_seconds

    @contextmanager
    def _state(self) -> Iterator[SqliteState]:
        with self._context.state() as state:
            yield state

    # ---- reads -----------------------------------------------------------------------

    def list(self, who: Who, *, include_cleared: bool = False) -> list[HaltView]:
        """Halts the caller can see, newest first: global ones, their own
        user halts and those of portfolios they own. By default only the
        halts in force today."""
        scope = _scope(who)
        today = _today()
        with self._state() as state:
            halts = list_halts(state, include_cleared=include_cleared, on=today)
            return [
                self._view(state, h, today, scope) for h in halts if self._visible(state, scope, h)
            ]

    def get(self, who: Who, halt_id: int) -> HaltView:
        scope = _scope(who)
        with self._state() as state:
            return self._view(state, self._load(state, scope, halt_id), _today(), scope)

    # ---- the kill switch ---------------------------------------------------------------

    @_logged_run
    def engage_kill(
        self, who: Who, request: KillSwitchRequest, *, ip: str | None = None
    ) -> HaltView:
        """Stop new orders at ``request.scope``. Idempotent: a kill switch
        already on at that scope is returned as it is."""
        pressed = time.monotonic()
        scope = _scope(who)
        role = Role(scope.role)
        _check(
            who,
            Permission.TRADING_STOP,
            scope.is_service or role.can_trade or role.can_stop_all,
            "the kill switch needs a role that can trade or a deputy",
        )
        if role is Role.DEPUTY and request.scope != "global":
            raise ValidationError("a deputy stops every portfolio at once (scope global)")
        user_id: str | None = None
        portfolio_id: str | None = None
        with self._state() as state:
            if request.scope == "global":
                _check(
                    who,
                    Permission.TRADING_STOP_ALL,
                    scope.is_service or role.can_stop_all,
                    "only an admin or the deputy can stop every portfolio",
                )
            elif request.scope == "user":
                if scope.is_service:
                    raise ValidationError("a service has no portfolios of its own")
                user_id = scope.user_id
            else:
                if not request.portfolio_id:
                    raise ValidationError("Stop trading for one portfolio needs portfolio_id")
                portfolio_id = self._owned(state, scope, request.portfolio_id)
            mode = "buys" if request.buys_only else "all"
            with state.transaction():
                halt, created = trip_halt(
                    state,
                    "kill",
                    reason=request.reason,
                    actor=scope.actor,
                    scope=request.scope,
                    user_id=user_id,
                    portfolio_id=portfolio_id,
                    halt=mode,
                    on=_today(),
                )
                escalated_from = None
                if not created and mode == "all" and halt.halt == "buys":
                    escalated_from = halt.id
                    halt = escalate_halt(state, halt.id, actor=scope.actor, reason=request.reason)
                if created or escalated_from is not None:
                    details = {
                        "scope": request.scope,
                        "user_id": user_id,
                        "buys_only": request.buys_only,
                        "reason": request.reason,
                        "via": _source(who),
                    }
                    if escalated_from is not None:
                        details["escalated_from"] = escalated_from
                    AuditLog(state).record(
                        scope.actor,
                        "kill_switch.engage" if created else "kill_switch.escalate",
                        "risk_halt",
                        str(halt.id),
                        portfolio_id=portfolio_id,
                        details=details,
                        ip=ip,
                    )
            if created or escalated_from is not None:
                notify_trip(state, halt)
            _log.warning(
                "kill_switch.engaged",
                halt_id=halt.id,
                scope=request.scope,
                created=created,
                escalated_from=escalated_from,
                actor=scope.actor,
            )
            self._cancel_working(state, scope, halt, ip, pressed)
            # Pending order drafts are held, not cancelled: they cannot be
            # approved and do not expire while this halt is on (REQ-UX-SAFE-4).
            return self._view(state, halt, _today(), scope)

    def engage_practice(
        self, who: Principal, portfolio_id: str, *, reason: str, ip: str | None = None
    ) -> HaltView:
        """The deputy's yearly practice (REQ-OPS-ABS-6): the same stop on the
        one paper portfolio an admin arranged. A deputy has no other way to a
        single portfolio, and one that trades real money is refused."""
        pressed = time.monotonic()
        scope = _scope(who)
        _check(
            who,
            Permission.TRADING_STOP,
            Role(scope.role) is Role.DEPUTY,
            "only the deputy practises",
        )
        with self._state() as state:
            if portfolio_trades_real_money(state, self._context.settings, portfolio_id):
                raise ValidationError("a practice never stops a real-money portfolio")
            with state.transaction():
                halt, created = trip_halt(
                    state,
                    "kill",
                    reason=reason,
                    actor=scope.actor,
                    scope="portfolio",
                    portfolio_id=portfolio_id,
                    halt="all",
                    on=_today(),
                )
                if not created and halt.halt == "buys":
                    halt = escalate_halt(state, halt.id, actor=scope.actor, reason=reason)
                AuditLog(state).record(
                    scope.actor,
                    "kill_switch.engage",
                    "risk_halt",
                    str(halt.id),
                    portfolio_id=portfolio_id,
                    details={"scope": "portfolio", "reason": reason, "practice": True},
                    ip=ip,
                )
            if created:
                notify_trip(state, halt)
            self._cancel_working(state, scope, halt, ip, pressed)
            return self._view(state, halt, _today(), scope)

    @_logged_run
    def resume_kill(
        self, who: Who, halt_id: int, request: ResumeRequest, *, ip: str | None = None
    ) -> HaltView:
        """Turn a kill switch off with a reason.

        When it covers a book that trades real money it also needs
        :data:`RESUME_PHRASE` typed exactly and, for a person, a second
        factor checked in the last few minutes (step-up), so API tokens are
        refused (``StepUpRequired``). A paper-only resume needs neither
        (PORT3). A bare :class:`Scope` is the CLI, where shell access already
        implies admin; it still types the phrase for real money."""
        scope = _scope(who)
        _check(
            who,
            Permission.KILLSWITCH_USER,
            scope.is_service or Role(scope.role).can_trade,
            "resuming needs a role that can trade",
        )
        with self._state() as state:
            halt = self._load(state, scope, halt_id)
            if halt.kind != "kill":
                raise ValidationError(f"halt {halt_id} is a {halt.kind} halt; clear it instead")
            live = self._real_money(state, halt)
            if live:
                if isinstance(who, Principal):
                    require(who, Permission.KILLSWITCH_RESUME)
                if request.confirmation.strip() != RESUME_PHRASE:
                    raise ValidationError(
                        f"this covers real money: type {RESUME_PHRASE!r} to resume trading"
                    )
            checks = self._resume_checks(state, halt, scope)
            failed = [c for c in checks if c.passed is False]
            if failed and not request.override_checks:
                # Read by people in the console, so no field names: an API
                # caller finds ``override_checks`` in the request's schema.
                names = ", ".join(dict.fromkeys(c.name.replace("_", " ") for c in failed))
                raise ConflictError(
                    f"trading was not resumed, because these checks failed: {names}."
                    " Fix them and resume again, or check Resume anyway"
                )
            extra = {
                "checks": [c.model_dump() for c in checks],
                "override_checks": bool(failed and request.override_checks),
                "real_money": live,
            }
            view = self._clear(
                state, who, halt, request.reason, "kill_switch.resume", ip, extra=extra
            )
            _release_drafts(state, get_halt(state, halt.id))
            return view

    def resume_checks(self, who: Who, halt_id: int) -> ResumeChecksView:
        """The checks a resume of this kill switch runs, read now. Nothing
        is sent and nothing is written."""
        scope = _scope(who)
        with self._state() as state:
            halt = self._load(state, scope, halt_id)
            if halt.kind != "kill":
                raise ValidationError(f"halt {halt_id} is a {halt.kind} halt; clear it instead")
            checks = self._resume_checks(state, halt, scope)
        return ResumeChecksView(
            halt_id=halt.id,
            passed=all(c.passed is not False for c in checks),
            checks=checks,
        )

    def _resume_checks(self, state: SqliteState, halt: Halt, scope: Scope) -> list[ResumeCheckView]:
        """Per covered portfolio, :func:`portfolio_resume_checks` through its
        broker. A broker that cannot be opened fails ``gateway_up``.

        Balances and holdings are private, so a person sees the checks of
        their own portfolios. An admin, who lifts a global halt, gets one
        line for everyone else's: how many failed."""
        mine = None if scope.is_service else _portfolios_of(state, scope.user_id)
        out: list[ResumeCheckView] = []
        others: list[bool] = []
        with _closed_together() as opened:
            for portfolio_id in covered_portfolios(state, halt):
                own = mine is None or portfolio_id in mine
                if not own and not _is_admin(scope):
                    continue
                found = self._checks_of(state, portfolio_id, opened)
                if own:
                    out.extend(ResumeCheckView(**c.__dict__) for c in found)
                elif found:
                    others.append(all(c.passed is not False for c in found))
        if others:
            failed = others.count(False)
            out.append(
                ResumeCheckView(
                    name="other_portfolios",
                    passed=not failed,
                    detail=f"{failed} of {len(others)} at a broker failed a check",
                )
            )
        return out

    def _checks_of(
        self, state: SqliteState, portfolio_id: str, opened: list[object]
    ) -> list[ResumeCheck]:
        """The resume checks of one portfolio, none when it trades at no
        broker or its connection does not trade (it only reads the account, or
        its provider is switched off): a resume sends nothing there. Its
        broker goes to ``opened``, for the caller to close."""
        from stonks.connections.base import CapabilityMissing, ProviderDisabled
        from stonks.execution.cancel import working_order_ids
        from stonks.production.resume_checks import ResumeCheck, portfolio_resume_checks

        try:
            broker = self._brokers(portfolio_id)
            if broker is None:
                return []
            opened.append(broker)
            settings = self._context.settings.production.live.resume
            return portfolio_resume_checks(state, portfolio_id, broker, settings=settings)
        except Exception as exc:
            reads_only = isinstance(exc, CapabilityMissing | ProviderDisabled)
            if reads_only and not working_order_ids(state, portfolio_id):
                return []
            return [ResumeCheck("gateway_up", False, f"no broker: {exc}", portfolio_id)]

    # ---- other halts -------------------------------------------------------------------

    @_logged_run
    def clear(
        self, who: Who, halt_id: int, request: ClearHaltRequest, *, ip: str | None = None
    ) -> HaltView:
        """The logged reset of a circuit-breaker or operational halt. On a
        book that trades real money a person needs a fresh second factor
        (PORT4): clearing reopens buys with real money."""
        scope = _scope(who)
        with self._state() as state:
            halt = self._load(state, scope, halt_id)
            if halt.kind == "kill":
                raise ValidationError("Stop trading is lifted with resume")
            self._check_restore_halt(state, who, halt)
            live = self._real_money(state, halt)
            if live and isinstance(who, Principal):
                require(who, Permission.RISK_RESET_LIVE)
            return self._clear(
                state, who, halt, request.reason, "risk_halt.clear", ip,
                extra={"real_money": live},
            )  # fmt: skip

    def _check_restore_halt(self, state: SqliteState, who: Who, halt: Halt) -> None:
        """A halt a restore opened (REQ-OPS-BAK-18) is cleared by an admin,
        and only once a reconcile since the restore passed and no ticket
        from before it still waits to be sent. The operational halt a
        restore keeps on ends by itself when a health check passes
        (REQ-PORT-CC-10), so nobody clears it by hand."""
        from stonks.production.restore_halts import restore_halt_blockers, restored_at

        if restored_at(state, halt) is None:
            return
        _check(
            who,
            Permission.RISK_GLOBAL,
            _is_admin(_scope(who)),
            "only an admin can clear a halt a restore opened",
        )
        problems = restore_halt_blockers(state, halt)
        if problems:
            raise ConflictError(
                "this halt was kept on by a restore and stays until the restored data is"
                " checked. " + " ".join(problems)
            )

    # ---- stop one strategy (PORT5) ----------------------------------------------------

    @_logged_run
    def stop_strategy(
        self, who: Who, request: StrategyStopRequest, *, ip: str | None = None
    ) -> list[StrategyStopView]:
        """Stop ``request.strategy_id`` in one portfolio of the caller's, or
        in every portfolio of theirs that follows it. Its new orders stop
        there; its exits and the positions it holds go on. Idempotent."""
        scope = _scope(who)
        _check(
            who,
            Permission.KILLSWITCH_USER,
            not scope.is_service and Role(scope.role).can_trade,
            "stopping a strategy needs a role that can trade",
        )
        if scope.is_service:
            raise ValidationError("a service has no portfolios of its own")
        with self._state() as state:
            if request.portfolio_id:
                targets = [self._owned(state, scope, request.portfolio_id)]
            else:
                targets = _followed_in(state, scope.user_id or "", request.strategy_id)
                if not targets:
                    raise ValidationError(f"none of your portfolios follows {request.strategy_id}")
            out: list[StrategyStopView] = []
            for portfolio_id in targets:
                try:
                    stop, created = stop_strategy(
                        state,
                        portfolio_id=portfolio_id,
                        strategy_id=request.strategy_id,
                        user_id=scope.user_id or "",
                        actor=scope.actor,
                        reason=request.reason,
                    )
                except StrategyStopError as exc:
                    raise ValidationError(str(exc)) from exc
                if created:
                    AuditLog(state).record(
                        scope.actor,
                        "strategy_stop.engage",
                        "strategy_stop",
                        str(stop.id),
                        portfolio_id=portfolio_id,
                        details={"strategy_id": request.strategy_id, "reason": request.reason},
                        ip=ip,
                    )
                self._stop_strategy_parents(state, portfolio_id, request.strategy_id)
                out.append(self._stop_view(state, stop))
            return out

    def _stop_strategy_parents(
        self, state: SqliteState, portfolio_id: str, strategy_id: str
    ) -> None:
        """Stop the strategy's sliced parents in the portfolio at once, so
        no further opening slice goes out. Never raises: the stop stands,
        and the ``algo_slices`` job stops them on its next pass anyway."""
        from stonks.execution.brokers.base import close_broker, ensure_broker_ready
        from stonks.production.algo_slices import has_working_parents, stop_strategy_parents

        broker: object | None = None
        try:
            if not has_working_parents(state, portfolio_id):
                return  # nothing is sliced there, so no broker is opened
            try:
                broker = self._brokers(portfolio_id)
                ensure_broker_ready(broker)
            except Exception as exc:
                _log.error(
                    "strategy_stop.broker_unavailable", portfolio_id=portfolio_id, error=str(exc)
                )
                close_broker(broker)
                broker = None
            stop_strategy_parents(state, broker, portfolio_id, strategy_id)
        except Exception as exc:
            _log.error(
                "strategy_stop.stop_parents_failed", portfolio_id=portfolio_id, error=str(exc)
            )
        finally:
            close_broker(broker)

    def strategy_stops(self, who: Who, *, include_cleared: bool = False) -> list[StrategyStopView]:
        """The caller's strategy stops, newest first (a service sees all)."""
        scope = _scope(who)
        with self._state() as state:
            user = None if scope.is_service else scope.user_id
            return [
                self._stop_view(state, s)
                for s in list_stops(state, include_cleared=include_cleared, user_id=user)
            ]

    @_logged_run
    def resume_strategy(
        self, who: Who, stop_id: int, request: ClearHaltRequest, *, ip: str | None = None
    ) -> StrategyStopView:
        """Let a stopped strategy open orders again in that portfolio. On a
        book that trades real money a person needs a fresh second factor."""
        scope = _scope(who)
        with self._state() as state:
            try:
                stop = get_stop(state, stop_id)
            except StrategyStopError:
                stop = None
            if stop is None or not (scope.is_service or stop.user_id == scope.user_id):
                raise NotFoundError(f"strategy stop {stop_id} not found")
            live = portfolio_trades_real_money(state, self._context.settings, stop.portfolio_id)
            if isinstance(who, Principal):
                require(who, Permission.RISK_RESET_LIVE if live else Permission.KILLSWITCH_USER)
            try:
                with state.transaction():
                    resumed = resume_strategy(
                        state, stop_id, actor=scope.actor, reason=request.reason
                    )
                    AuditLog(state).record(
                        scope.actor,
                        "strategy_stop.resume",
                        "strategy_stop",
                        str(stop_id),
                        portfolio_id=stop.portfolio_id,
                        details={
                            "strategy_id": stop.strategy_id,
                            "reason": request.reason,
                            "real_money": live,
                        },
                        ip=ip,
                    )
            except StrategyStopError as exc:
                raise ValidationError(str(exc)) from exc
            return self._stop_view(state, resumed)

    def _stop_view(self, state: SqliteState, stop: StrategyStop) -> StrategyStopView:
        live = portfolio_trades_real_money(state, self._context.settings, stop.portfolio_id)
        return StrategyStopView.of(stop, real_money=live)

    # ---- helpers -----------------------------------------------------------------------

    def _cancel_working(
        self, state: SqliteState, scope: Scope, halt: Halt, ip: str | None, pressed: float
    ) -> None:
        """Cancel the working broker orders of every portfolio ``halt``
        covers (only opening orders for a reduce-only ``buys`` halt: buys and
        short sales, never covers, BE-12), and stop its sliced parents.
        Runs on every engage, so pressing again retries a cancel that
        failed. Each portfolio's route runs on its own worker with its own
        state connection, side by side (REQ-LEAD-BRK-8). A route that cannot
        be reached, or has not answered after ``route_seconds``, queues
        every working order of that portfolio for the ``halt_cancels`` job
        (REQ-EXEC-HALT-10), and one that cannot cancel leaves them to a
        person, so nothing left working goes unsaid. A gateway that is down
        is asked once, not once per order. Each result goes to the audit
        trail as it comes, and the time from the press (``pressed``,
        monotonic) to the first answer of a broker is kept against
        :data:`FIRST_CANCEL_SECONDS` (REQ-PORT-HALT-9). A portfolio with
        nothing working and no send in flight needs no broker, so none is
        opened for it. One with a send in flight starts last, so waiting for
        it never delays another one's cancels (REQ-EXEC-HALT-12). The
        brokers are closed together, after the last route answered: those on
        one gateway share its session, and IBKR may refuse an id that comes
        back at once. Never raises."""
        from stonks.execution.cancel import CancelSummary, working_order_ids
        from stonks.production.send_lock import sending_elsewhere

        reduce_only = halt.halt == "buys"
        covered = covered_portfolios(state, halt)
        # never raises, and says no when it cannot tell
        busy = {pid: sending_elsewhere(state, pid) for pid in covered}
        routes: list[_Route] = []
        for pid in sorted(covered, key=lambda p: busy[p]):
            # The halt is on, so a send that starts now stops itself. One in
            # flight was looked for first: its order may land after this.
            try:
                idle = not busy[pid] and not working_order_ids(
                    state, pid, openings_only=reduce_only
                )
            except Exception as exc:  # its worker looks again
                _log.error("kill_switch.cancel_failed", portfolio_id=pid, error=str(exc))
                idle = False
            if not idle:
                routes.append(_Route(pid, threading.Event()))
            else:
                _stop_parents(state, None, pid, halt)
        if not routes:
            return
        press = _Press(pressed)
        #: Set once every route answered (or the time is up): close now.
        close_now = threading.Event()
        if len(routes) > ROUTE_WORKERS:
            close_now.set()  # a worker that waited would hold a queued route back
        pool = ThreadPoolExecutor(
            max_workers=min(len(routes), ROUTE_WORKERS), thread_name_prefix="kill-route"
        )
        for route in routes:
            # a copy of this context, so the worker's log lines carry the
            # halt's run_id too (REQ-PORT-CC-5)
            run = contextvars.copy_context().run
            route.closed = pool.submit(
                run, self._cancel_route, route, scope.actor, halt, covered, ip, press, close_now
            )
        until = time.monotonic() + self._route_seconds
        for route in routes:
            route.done.wait(max(0.0, until - time.monotonic()))
        answered = [route for route in routes if route.done.is_set()]
        press.over.set()
        close_now.set()
        # a late route ends in the background and the ledger shows what it
        # did, nothing waits for it here
        pool.shutdown(wait=False, cancel_futures=True)
        wait([r.closed for r in answered if r.closed is not None], timeout=CLOSE_SECONDS)
        first = press.first
        for route in routes:
            pid = route.portfolio_id
            summary = route.summary
            try:
                if route.broke or route not in answered:
                    if not route.broke:
                        _log.error(
                            "kill_switch.route_timeout",
                            portfolio_id=pid,
                            seconds=self._route_seconds,
                        )
                    _stop_parents(state, None, pid, halt)
                    left = working_order_ids(state, pid, openings_only=reduce_only)
                    summary = CancelSummary(failed=tuple(left), unreachable=True)
                if summary is not None:
                    self._record_cancels(state, scope, halt, pid, summary, ip, first)
            except Exception as exc:  # the other portfolios still get their rows
                _log.error("kill_switch.record_failed", portfolio_id=pid, error=str(exc))
        if first is not None:
            log = _log.warning if first > FIRST_CANCEL_SECONDS else _log.info
            log(
                "kill_switch.first_cancel",
                halt_id=halt.id,
                seconds=round(first, 3),
                target_seconds=FIRST_CANCEL_SECONDS,
            )

    def _cancel_route(
        self,
        route: _Route,
        actor: str,
        halt: Halt,
        covered: list[str],
        ip: str | None,
        press: _Press,
        close_now: threading.Event,
    ) -> None:
        """One portfolio's cancels, on this worker's own state connection.
        The broker is opened and closed here too: a state connection stays
        in the thread that opened it. Never raises."""
        with _closed_together() as opened:
            try:
                with self._context.state() as state:
                    route.summary = self._cancel_portfolio(
                        state, route.portfolio_id, actor, halt, covered, ip, press, opened
                    )
            except Exception as exc:
                route.broke = True  # the press queues what still works
                _log.error(
                    "kill_switch.cancel_failed", portfolio_id=route.portfolio_id, error=str(exc)
                )
            route.done.set()
            close_now.wait(self._route_seconds)

    def _cancel_portfolio(
        self,
        state: SqliteState,
        portfolio_id: str,
        actor: str,
        halt: Halt,
        covered: list[str],
        ip: str | None,
        press: _Press,
        opened: list[object],
    ) -> CancelSummary | None:
        """``None`` when the portfolio trades at no broker."""
        from stonks.execution.brokers.base import ensure_broker_ready
        from stonks.execution.cancel import (
            CancelResult,
            CancelSummary,
            cancel_working_orders,
            sweep_after_sends,
            working_order_ids,
        )

        reduce_only = halt.halt == "buys"
        broker: object | None = None
        fallback = False
        cancelled: Sequence[str] = ()
        left = functools.partial(working_order_ids, state, portfolio_id, openings_only=reduce_only)
        trail = CancelTrail(state, actor, halt.id, portfolio_id, ip)

        def on_result(client_id: str, result: CancelResult) -> None:
            press.answered()
            trail.result(client_id, result)

        try:
            try:
                broker = self._brokers(portfolio_id)
                if broker is None:
                    return None
                opened.append(broker)
                ensure_broker_ready(broker)
            except Exception as exc:
                _log.error(
                    "kill_switch.broker_unavailable", portfolio_id=portfolio_id, error=str(exc)
                )
                summary = CancelSummary(failed=tuple(left()), unreachable=True)
                trail.not_reached(list(summary.failed))
            else:
                if press.over.is_set():  # queued for the retry job already
                    return None
                fallback = _may_cancel_all(halt, covered, broker)
                summary = cancel_working_orders(
                    broker,
                    state,
                    portfolio_id=portfolio_id,
                    openings_only=reduce_only,
                    global_fallback=fallback,
                    on_start=trail.start,
                    on_result=on_result,
                )
            cancelled = summary.cancelled  # on record even if the next sweep breaks
            if press.over.is_set():
                # The press queued the rest. The halt may be lifted by now, so
                # a second sweep could take orders placed after it.
                return summary
            if summary.unreachable:
                broker = None  # not asked again, here nor for the slices
            if summary.unsupported:  # nothing here can cancel: a person does
                summary = CancelSummary(failed=tuple(left()), unsupported=True)
            _stop_parents(state, broker, portfolio_id, halt)
            if not summary.unsupported:
                # a send in flight during the press: wait for it, sweep again
                summary = sweep_after_sends(
                    broker,
                    state,
                    summary,
                    portfolio_id=portfolio_id,
                    openings_only=reduce_only,
                    global_fallback=fallback,
                    on_start=trail.start,
                    on_result=on_result,
                )
                if summary.unreachable:
                    broker = None
                if not press.over.is_set():
                    # a parent that send started while the press waited
                    _stop_parents(state, broker, portfolio_id, halt)
            return summary
        except Exception as exc:
            _log.error("kill_switch.cancel_failed", portfolio_id=portfolio_id, error=str(exc))
            return CancelSummary(cancelled=tuple(cancelled), failed=tuple(left()))

    def _record_cancels(
        self,
        state: SqliteState,
        scope: Scope,
        halt: Halt,
        portfolio_id: str,
        summary: CancelSummary,
        ip: str | None,
        first: float | None = None,
    ) -> None:
        """One audit row per portfolio. Its failed list is the queue the
        ``halt_cancels`` job retries."""
        if not (summary.cancelled or summary.failed or summary.not_cancelled):
            return
        details: dict[str, Any] = {
            "cancelled": list(summary.cancelled),
            "failed": list(summary.failed),
        }
        if summary.not_cancelled:
            details["not_cancelled"] = list(summary.not_cancelled)
        if summary.unsupported:
            details["unsupported"] = True
        if first is not None:
            details["first_cancel_seconds"] = round(first, 3)
        AuditLog(state).record(
            scope.actor,
            CANCEL_ACTION,
            "risk_halt",
            str(halt.id),
            portfolio_id=portfolio_id,
            details=details,
            ip=ip,
        )

    def _clear(
        self,
        state: SqliteState,
        who: Who,
        halt: Halt,
        reason: str,
        action: str,
        ip: str | None,
        *,
        extra: dict[str, Any] | None = None,
    ) -> HaltView:
        scope = _scope(who)
        if halt.scope == "global":
            _check(
                who,
                Permission.KILLSWITCH_GLOBAL if halt.kind == "kill" else Permission.RISK_GLOBAL,
                _is_admin(scope),
                "only an admin can clear a global halt",
            )
        if halt.cleared:
            raise ValidationError(f"halt {halt.id} was already cleared")
        try:
            with state.transaction():
                cleared = clear_halt(state, halt.id, actor=scope.actor, reason=reason)
                AuditLog(state).record(
                    scope.actor,
                    action,
                    "risk_halt",
                    str(halt.id),
                    portfolio_id=halt.portfolio_id,
                    details={
                        "kind": halt.kind,
                        "scope": halt.scope,
                        "reason": reason,
                        "via": _source(who),
                        **(extra or {}),
                    },
                    ip=ip,
                )
        except HaltError as exc:
            raise ValidationError(str(exc)) from exc
        notify_cleared(state, cleared)
        return self._view(state, cleared, _today(), scope)

    def _real_money(self, state: SqliteState, halt: Halt) -> bool:
        """The halt covers a portfolio that trades real money."""
        return any_real_money(state, self._context.settings, covered_portfolios(state, halt))

    def _view(self, state: SqliteState, halt: Halt, today: date, scope: Scope) -> HaltView:
        active = halt.active_on(today)
        live = active and self._real_money(state, halt)
        on, off = _sources(state, halt)
        cancels: list[HaltCancelView] = []
        pending: list[str] = []
        elsewhere = 0
        if active and halt.kind == "kill":
            # A global halt shows to everyone, an order only to its owner. Who
            # can stop every portfolio gets the number not cancelled in others.
            mine = None if scope.is_service else _portfolios_of(state, scope.user_id)
            pending = pending_for(state, halt, on=today, portfolios=mine)
            for o in cancel_outcomes(state, halt):
                if mine is None or o.portfolio_id in mine:
                    cancels.append(HaltCancelView.of(o))
                elif o.status == "failed" and Role(scope.role).can_stop_all:
                    elsewhere += 1
        return HaltView.of(
            halt, today, real_money=live, source=on, cleared_source=off,
            cancels_pending=pending, cancels=cancels, cancels_failed_elsewhere=elsewhere,
        )  # fmt: skip

    def _owned(self, state: SqliteState, scope: Scope, portfolio_id: str) -> str:
        try:
            return owned_portfolio(state, scope, portfolio_id).id
        except NotFound as exc:
            raise NotFoundError(str(exc)) from exc

    def _visible(self, state: SqliteState, scope: Scope, halt: Halt) -> bool:
        if halt.scope == "global" or scope.is_service:
            return True
        if halt.scope == "user":
            return halt.user_id == scope.user_id
        try:
            owned_portfolio(state, scope, halt.portfolio_id or "")
        except NotFound:
            if not _is_admin(scope):
                return False
            # An admin sees and stops every engine book (ADV4), so the
            # halts on an engine book's portfolio are theirs to clear too
            # (REQ-ADV-IRISK-10).
            engine_books = {b.portfolio_id for b in self._context.settings.engine.books}
            if halt.portfolio_id in engine_books:
                return True
            # A halt a restore opened is the admins' to clear (REQ-OPS-BAK-18).
            from stonks.production.restore_halts import restored_at

            return restored_at(state, halt) is not None
        return True

    def _load(self, state: SqliteState, scope: Scope, halt_id: int) -> Halt:
        try:
            halt = get_halt(state, halt_id)
        except HaltError:
            halt = None
        if halt is None or not self._visible(state, scope, halt):
            raise NotFoundError(f"halt {halt_id} not found")
        return halt


def _portfolios_of(state: SqliteState, user_id: str | None) -> set[str]:
    rows = state.sql("SELECT id FROM portfolios WHERE owner_id = ?", [user_id])
    return {str(r["id"]) for r in rows}


def _may_cancel_all(halt: Halt, covered: list[str], broker: object) -> bool:
    """Whether the kill switch may fall back to cancelling every order at
    the broker (IBKR's ``reqGlobalCancel``) when single cancels fail, say
    because the running tick owns the orders (roadmap 19.17). Only a
    stop-all halt, and only when it covers every portfolio the broker's
    gateway serves: a global halt, or one naming all of them."""
    if halt.halt != "all":
        return False
    if halt.scope == "global":
        return True
    served = tuple(getattr(broker, "portfolios", ()) or ())
    return bool(served) and set(served) <= set(covered)


def _stop_parents(state: SqliteState, broker: object | None, portfolio_id: str, halt: Halt) -> None:
    """Stop the sliced parents the halt covers (REQ-EXEC-ALGO-10). Never
    raises: the halt stands."""
    from stonks.production.algo_slices import stop_parents

    try:
        stop_parents(
            state, broker, portfolio_id, reason=f"{halt.kind} ({halt.target})",
            buys_only=halt.halt == "buys",
        )  # fmt: skip
    except Exception as exc:
        _log.error("kill_switch.stop_parents_failed", portfolio_id=portfolio_id, error=str(exc))


def _followed_in(state: SqliteState, user_id: str, strategy_id: str) -> list[str]:
    """The ids of ``user_id``'s open portfolios with an enabled follow of
    ``strategy_id`` that places orders (paper, approve, automatic)."""
    rows = state.sql(
        "SELECT DISTINCT p.id FROM portfolios p JOIN subscriptions s ON s.portfolio_id = p.id"
        " WHERE p.owner_id = ? AND p.status != 'archived' AND s.strategy_id = ?"
        " AND s.enabled = 1 AND s.mode != 'notify' ORDER BY p.id",
        [user_id, strategy_id],
    )
    return [r["id"] for r in rows]


def _release_drafts(state: SqliteState, halt: Halt) -> None:
    """Resume gives the order drafts Stop trading held the time they had
    left (REQ-UX-SAFE-4). Never raises: the resume stands."""
    from stonks.production.order_drafts import release_held_drafts

    try:
        release_held_drafts(state, halt)
    except Exception as exc:
        _log.error("kill_switch.release_drafts_failed", halt_id=halt.id, error=str(exc))
