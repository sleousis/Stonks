"""SubscriptionService: your subscriptions to strategies, over the accounts
repository (design section 4, decision 2026-09-26).

- Every call is scoped to the caller. Another user's subscription or
  portfolio reads as missing (404).
- Subscribing and changing a subscription need ``portfolio.trade``.
- Switching to ``auto`` needs ``subscription.auto_enable``, which asks for
  a fresh second factor (403 ``step_up_required``), and then the auto gate:
  an active strategy, an active broker portfolio and at least
  ``MIN_PAPER_DAYS_FOR_AUTO`` paper trading days without a risk breach
  (409 ``auto_blocked`` with every blocker).
- Switching to ``approve`` (roadmap 19.8, optional: every order waits for
  a person) asks for the same step-up and checklist. So does approve to
  auto, which takes the person out of each order.
- A switch to ``approve`` or ``auto`` that passes the checklist also needs
  a reason and the portfolio's name typed (REQ-ACCT-SUB-7). Both go into
  the mode change's audit row. A missing or wrong one is a 422 and nothing
  changes.
- Starting or restarting an approve or auto book first replays its
  strategy over the last sessions (roadmap 23.15, ``app.replay``): no
  decision at all, or every call failing, is a blocker. P&L never is. The
  replay has a time limit, and past it the switch is refused with "replay
  took too long, try again" (REQ-ACCT-OPS-4).
- Turning a disabled or paused auto subscription back on (``enabled:
  true``) restarts real orders, so it asks for the same step-up and runs
  the same checklist (UX-02). A paused one is resumed. Turning it off
  needs neither.
- A follow of a strategy with a newer version says what changed, and only
  its owner moves it (REQ-LEAD-LIB-7, ``app.newer_versions``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import (
    MAX_WEIGHT,
    MIN_PAPER_DAYS_FOR_AUTO,
    AccountsError,
    AlreadyFollowing,
    AutoGateRefused,
    Mode,
    NotFound,
    Subscription,
    SubscriptionRepository,
)
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, FieldError, NotFoundError, ValidationError
from stonks.app.newer_versions import (
    MoveRequest,
    NewerVersion,
    move_follow,
    newer_version_of,
)
from stonks.app.serialize import UtcDatetime
from stonks.app.strategy_names import strategy_authors, strategy_names
from stonks.app.universe_access import UniverseAccess
from stonks.auth.policy import Permission, require, require_consent
from stonks.auth.principal import Principal
from stonks.core.clock import Clock
from stonks.store.state import SqliteState

ModeName = Literal["notify", "paper", "approve", "auto"]


class AutoBlocked(ConflictError):
    """The auto checklist failed; ``blockers`` lists every failing item."""

    code: ClassVar[str] = "auto_blocked"

    def __init__(self, blockers: list[str]) -> None:
        super().__init__("auto mode refused: " + "; ".join(blockers))
        self.blockers = list(blockers)

    def problem_extensions(self) -> dict[str, Any]:
        return {"blockers": self.blockers}


class SubscriptionView(BaseModel):
    id: str
    strategy_id: str
    #: The strategy's name people read (a starter's title, the Studio
    #: draft's name, or the id in words).
    strategy_name: str
    #: Who made the strategy, for the follow dialog (REQ-QUAL-COMP-6), or
    #: null when nobody is on record.
    strategy_author: str | None = None
    #: The strategy's catalog status (``active``, ``shadow``, ``retired``).
    strategy_status: str | None
    portfolio_id: str | None
    mode: ModeName
    weight: float
    enabled: bool
    paper_days_completed: int
    #: Paper trading days needed before auto (decision 2026-09-26).
    paper_days_required: int
    #: Every auto checklist item that fails today (empty: auto may be switched on).
    auto_blockers: list[str]
    #: Set while an auto subscription is paused (broker error, kill switch, ...).
    paused_reason: str | None
    auto_enabled_at: UtcDatetime | None
    created_at: UtcDatetime
    updated_at: UtcDatetime
    newer_version: NewerVersion | None = Field(
        default=None,
        description="Set while the strategy has a newer version by the same author. Nothing "
        "moves until you do.",
    )


class SubscriptionMove(BaseModel):
    """A follow moved to a newer version."""

    now: SubscriptionView = Field(description="Your follow of the newer version.")
    left: SubscriptionView = Field(
        description="The follow you moved from. Still on when the newer one started beside it."
    )


class SubscribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(min_length=1, max_length=128)
    #: Needed for ``paper`` (one of your portfolios); optional for ``notify``.
    portfolio_id: str | None = Field(default=None, max_length=64)
    #: New subscriptions start in ``notify`` or ``paper``; ``auto`` is refused (409).
    mode: ModeName = "notify"
    #: The strategy's share of the portfolio's risk budget (finite, at most 100).
    weight: float = Field(default=1.0, ge=0, le=MAX_WEIGHT, allow_inf_nan=False)


class SubscriptionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    mode: ModeName | None = None
    #: Written to the audit log with the change. Needed for a switch to
    #: approve or auto (REQ-ACCT-SUB-7).
    reason: str | None = Field(default=None, max_length=500)
    #: The portfolio's name as the person typed it, to confirm a switch to
    #: approve or auto (REQ-ACCT-SUB-7). Stored in the audit row.
    confirm_portfolio_name: str | None = Field(default=None, max_length=200)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except NotFound as exc:
        raise NotFoundError(str(exc)) from None
    except AutoGateRefused as exc:
        raise AutoBlocked(exc.reasons) from None
    except AlreadyFollowing as exc:
        raise ConflictError(str(exc)) from None
    except AccountsError as exc:
        raise ValidationError(str(exc)) from None


class SubscriptionService:
    def __init__(self, context: AppContext, *, clock: Clock | None = None) -> None:
        self._ctx = context
        #: The app clock the auto checklist reads "today" from (REQ-ACCT-SUB-13).
        self._clock = clock

    def _repo(self, state: SqliteState) -> SubscriptionRepository:
        return SubscriptionRepository(state, clock=self._clock)

    def list(self, principal: Principal) -> list[SubscriptionView]:
        """Your subscriptions, oldest first."""
        require(principal, Permission.READ)
        with self._ctx.state() as state, _errors():
            repo = self._repo(state)
            return [
                self._view(state, repo, principal, s) for s in repo.list_for_user(principal.scope)
            ]

    def subscribe(self, principal: Principal, request: SubscribeRequest) -> SubscriptionView:
        require(principal, Permission.PAPER_MANAGE)
        from stonks.quotas.service import quotas_for

        quotas_for(self._ctx).check(principal.user_id, "subscriptions_active")
        from stonks.app.option_strategies import refuse_strategy_book

        with self._ctx.state() as state, _errors():
            if Mode(request.mode).trades_live or _broker_book(
                state, principal, request.portfolio_id
            ):
                require(principal, Permission.PORTFOLIO_TRADE)
            if request.portfolio_id is not None:
                refuse_strategy_book(state, request.portfolio_id)
            UniverseAccess(self._ctx).check_follow(principal, request.strategy_id)
            repo = self._repo(state)
            sub = repo.subscribe(
                principal.scope,
                strategy_id=request.strategy_id,
                mode=Mode(request.mode),
                portfolio_id=request.portfolio_id,
                weight=request.weight,
            )
            return self._view(state, repo, principal, sub)

    def update(
        self, principal: Principal, subscription_id: str, request: SubscriptionUpdate
    ) -> SubscriptionView:
        """Change the mode and/or turn the subscription on or off. The mode
        change runs first, so a refused switch to auto changes nothing."""
        require(principal, Permission.PAPER_MANAGE)
        scope = principal.scope
        with self._ctx.state() as state, _errors():
            repo = self._repo(state)
            sub = repo.get(scope, subscription_id)
            if not _only_stops(sub, request):
                require_consent(principal)
            if request.enabled is True and not sub.enabled:
                from stonks.quotas.service import quotas_for

                quotas_for(self._ctx).check(principal.user_id, "subscriptions_active")
                UniverseAccess(self._ctx).check_follow(principal, sub.strategy_id)
            wants_live = request.mode is not None and Mode(request.mode).trades_live
            if (
                sub.mode.trades_live
                or wants_live
                or _broker_book(state, principal, sub.portfolio_id)
            ):
                # Viewers keep notify and paper follows on simulated books;
                # anything that can reach a broker stays with traders.
                require(principal, Permission.PORTFOLIO_TRADE)
            if request.mode is not None:
                mode = Mode(request.mode)
                typed: str | None = None
                if mode.trades_live and (mode is not sub.mode or sub.auto_paused):
                    require(principal, Permission.AUTO_ENABLE)
                    if not repo.auto_blockers(scope, sub.id):  # else set_mode refuses first
                        typed = _confirmed_name(state, sub, request)
                        self._check_replay(state, sub)
                sub = repo.set_mode(
                    scope, sub.id, mode, reason=request.reason, typed_portfolio_name=typed
                )
            restarts = (
                request.enabled is True
                and sub.mode.trades_live
                and (not sub.enabled or sub.auto_paused)
            )
            if restarts:
                # UX-02: back on in auto means real orders again: the same
                # step-up and checklist as switching to auto.
                require(principal, Permission.AUTO_ENABLE)
                blockers = repo.auto_blockers(scope, sub.id)
                if blockers:
                    raise AutoBlocked(blockers)
                self._check_replay(state, sub)
                if sub.auto_paused:
                    sub = repo.set_mode(scope, sub.id, sub.mode, reason=request.reason)
            if request.enabled is not None:
                change = repo.enable if request.enabled else repo.disable
                sub = change(scope, sub.id, reason=request.reason)
            return self._view(state, repo, principal, sub)

    def move(
        self, principal: Principal, subscription_id: str, request: MoveRequest
    ) -> SubscriptionMove:
        """Move one of your follows to the newer version of its strategy. It
        never starts trades with real money: see ``app.newer_versions``."""
        require(principal, Permission.PAPER_MANAGE)
        require_consent(principal)
        from stonks.app.option_strategies import refuse_strategy_book
        from stonks.quotas.service import quotas_for

        with self._ctx.state() as state, _errors():
            repo = self._repo(state)
            sub = repo.get(principal.scope, subscription_id)
            if _broker_book(state, principal, sub.portfolio_id):
                require(principal, Permission.PORTFOLIO_TRADE)
            if sub.portfolio_id is not None:
                refuse_strategy_book(state, sub.portfolio_id)
            offer = newer_version_of(state, sub)
            if offer is not None and (
                offer.move == "beside" or (offer.move == "switch" and not sub.enabled)
            ):  # one more follow is on
                quotas_for(self._ctx).check(principal.user_id, "subscriptions_active")
            UniverseAccess(self._ctx).check_follow(principal, request.to)
            moved = move_follow(state, repo, principal, sub.id, request.to)
            now, left = (
                self._view(state, repo, principal, repo.get(principal.scope, i))
                for i in (moved.now, moved.left)
            )
            return SubscriptionMove(now=now, left=left)

    def _check_replay(self, state: SqliteState, sub: Subscription) -> None:
        """Roadmap 23.15: an approve or auto book that starts or restarts
        first replays its strategy over the last sessions. No decision at
        all, or every call failing, refuses it. Recent P&L never does."""
        from stonks.app.replay import run_replay

        report = run_replay(self._ctx, state, [sub.strategy_id])
        if report.timed_out:
            raise AutoBlocked(report.blockers())  # REQ-ACCT-OPS-4
        if report.passed is False:
            raise AutoBlocked([f"recent replay: {b}" for b in report.blockers()])

    @staticmethod
    def _view(
        state: SqliteState, repo: SubscriptionRepository, principal: Principal, s: Subscription
    ) -> SubscriptionView:
        rows = state.sql("SELECT status FROM strategies WHERE id = ?", [s.strategy_id])
        blockers = [] if s.mode.trades_live and not s.auto_paused else None
        if blockers is None:
            blockers = repo.auto_blockers(principal.scope, s.id)
        return SubscriptionView(
            id=s.id,
            strategy_id=s.strategy_id,
            strategy_name=strategy_names(state, [s.strategy_id])[s.strategy_id],
            strategy_author=strategy_authors(state, [s.strategy_id])[s.strategy_id],
            strategy_status=rows[0]["status"] if rows else None,
            portfolio_id=s.portfolio_id,
            mode=s.mode.value,
            weight=s.weight,
            enabled=s.enabled,
            paper_days_completed=s.paper_days_completed,
            paper_days_required=MIN_PAPER_DAYS_FOR_AUTO,
            auto_blockers=blockers,
            paused_reason=s.paused_reason,
            auto_enabled_at=datetime.fromisoformat(s.auto_enabled_at)
            if s.auto_enabled_at
            else None,
            created_at=datetime.fromisoformat(s.created_at),
            updated_at=datetime.fromisoformat(s.updated_at),
            newer_version=newer_version_of(state, s),
        )


def _only_stops(sub: Subscription, request: SubscriptionUpdate) -> bool:
    """The change turns the follow off or steps it back from real orders to
    paper or signals. That never waits for a notice (Owner S10)."""
    if request.enabled is True:
        return False
    if request.mode is None:
        return request.enabled is False
    mode = Mode(request.mode)
    return mode is Mode.NOTIFY or (mode is Mode.PAPER and sub.mode.trades_live)


def _confirmed_name(state: SqliteState, sub: Subscription, request: SubscriptionUpdate) -> str:
    """REQ-ACCT-SUB-7: the reason and the typed portfolio name of a switch
    to approve or auto. Returns the name as matched."""
    if not (request.reason or "").strip():
        raise FieldError("reason", "reason_required", "Say why you switch this follow.")
    typed = (request.confirm_portfolio_name or "").strip()
    if not typed:
        raise FieldError(
            "confirm_portfolio_name",
            "portfolio_name_required",
            "Type the portfolio's name to confirm.",
        )
    rows = state.sql("SELECT name FROM portfolios WHERE id = ?", [sub.portfolio_id])
    if not rows or typed != str(rows[0]["name"]).strip():
        raise FieldError(
            "confirm_portfolio_name",
            "portfolio_name_mismatch",
            "The name you typed is not this portfolio's name.",
        )
    return typed


def _broker_book(state: SqliteState, principal: Principal, portfolio_id: str | None) -> bool:
    """True when ``portfolio_id`` is one of the caller's broker portfolios
    (a missing or foreign id is left to the repository's 404)."""
    if portfolio_id is None:
        return False
    rows = state.sql(
        "SELECT kind FROM portfolios WHERE id = ? AND owner_id = ?",
        [portfolio_id, principal.user_id],
    )
    return bool(rows) and rows[0]["kind"] == "broker"
