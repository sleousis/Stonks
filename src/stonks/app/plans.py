"""PlanService: regular investing plans (Gap 2 of docs/requirements/lead.md).

A plan puts a set amount into one of your portfolios on a schedule
(:mod:`stonks.plans`). This service is the one door for the API, the CLI,
MCP and the scheduler:

- Every call is scoped to the caller: another person's plan reads as
  missing (404), admins included.
- Reading needs ``data.read``. Everything else a person does with a plan
  needs ``portfolio.manage``, like deposits.
- A plan on a fixed mix runs a portfolio alone (REQ-LEAD-PLAN-9): a
  portfolio that follows strategies which trade takes none, and a second
  mix plan on one portfolio is refused. A plan on a strategy needs the
  portfolio to follow that strategy.
- **The way to real money (REQ-LEAD-PLAN-3).** A plan starts as reminders
  or on paper. ``book = "broker"`` is saved only when nothing of
  :meth:`PlanService.broker_missing` is left: the plan's own paper days, a
  live stage that sends orders, a connection that can trade and the
  person's account checks. No admin has a part in it, and a fixed mix needs
  no lab test because it claims no edge. Putting more real money at stake
  asks for a fresh second factor (:mod:`stonks.app.plan_changes`).
- **Drafts (REQ-LEAD-EASE-3).** An API token, MCP, the assistant and
  Telegram can read and draft on a real-money plan. Only a signed-in
  person changes one.
- Running every due plan (``run``) is an operator action
  (``operations.run``), used by the scheduler.

What a date does is in :mod:`stonks.app.plan_actions`, what a plan would do
in :mod:`stonks.app.plan_previews`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, ClassVar, NoReturn

from stonks.accounts import NotFound, owned_portfolio
from stonks.accounts import Portfolio as AccountPortfolio
from stonks.app import plan_costs
from stonks.app import plan_previews as previews
from stonks.app.buyable import blocked_tickers, refusal
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.plan_actions import AppPlanActions, trades_at_broker
from stonks.app.plan_changes import PlanSnapshot, require_plan_change
from stonks.app.plan_views import (
    PlanAction,
    PlanBrokerPath,
    PlanBuyLineView,
    PlanCostView,
    PlanCreate,
    PlanDateView,
    PlanDraftCreate,
    PlanDraftView,
    PlanLineMark,
    PlanNextView,
    PlanOwnPlanView,
    PlanPreviewAsk,
    PlanPreviewView,
    PlanRebalanceView,
    PlanReplayView,
    PlanRunView,
    PlanStopView,
    PlanView,
    PlanWholeFundView,
    SplitQuestionView,
    aware,
    line_view,
)
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.notify.events import Event
from stonks.plans import drafts, runner, whole_fund
from stonks.plans.books import PlanBook, paper_days, plan_book, stage_sends
from stonks.plans.guard import follows_trading, mix_plan_on
from stonks.plans.runner import PlanRow, PlanStopped, PlanWaits, RunSummary
from stonks.plans.splits import SplitQuestion
from stonks.plans.stops import open_stops
from stonks.plans.store import change_plan, create_plan, set_status, skip_next
from stonks.plans.terms import MixTarget, PlanTerms, StrategyTarget
from stonks.portfolio.plan_cash import MissedChoice
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.app.lab import BacktestRequest

__all__ = [
    "DRAFT_ONLY",
    "DraftOnlyError",
    "PlanService",
    "PlanServices",
    "SplitQuestionError",
]

_log = get_logger("stonks.app.plans")

#: Who may only draft a change to a real-money plan.
DRAFT_ONLY: Mapping[str, str] = {
    "token": "an API token",
    "legacy": "an API token",
    "assistant": "the assistant",
    "telegram": "Telegram",
}


#: Real money: orders at the broker, or a list the person buys by hand.
REAL_MONEY_BOOKS: frozenset[str] = frozenset({"own", "real"})


class DraftOnlyError(ConflictError):
    """A change to a real-money plan from outside the app. Send it as a
    draft, which the person applies in the app."""

    title = "Only a draft from here"
    code: ClassVar[str] = "plan_draft_only"


class SplitQuestionError(ConflictError):
    """The numbers typed for a line look like shares from before a split.
    Nothing was stored: send them again with ``counted``."""

    title = "Old shares or new shares?"
    code: ClassVar[str] = "plan_split_question"

    def __init__(self, question: SplitQuestion) -> None:
        super().__init__(str(question))
        self.question = SplitQuestionView.of(question)

    def problem_extensions(self) -> dict[str, Any]:
        return {"split": self.question.model_dump(mode="json")}


@dataclass(frozen=True)
class PlanServices:
    """The services a plan uses for its orders and checks, for a process
    without the whole app (the scheduler, the CLI)."""

    manual_orders: Any
    execution: Any
    buyable: Any

    @classmethod
    def build(cls, context: AppContext) -> PlanServices:
        from stonks.app.buyable import BuyableService
        from stonks.app.manual_orders import ManualOrdersService
        from stonks.app.planner import ExecutionService

        return cls(
            manual_orders=ManualOrdersService(context),
            execution=ExecutionService(context),
            buyable=BuyableService(context),
        )


class PlanService:
    @classmethod
    def standalone(cls, context: AppContext) -> PlanService:
        """The service in a process without the whole app."""
        return cls(context, services=PlanServices.build(context))

    def __init__(
        self,
        context: AppContext,
        *,
        services: Any | None = None,
        publisher: Callable[[SqliteState], Callable[[Event], Any]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._services = services
        self._publisher = publisher
        self._clock = clock or SYSTEM_CLOCK.now

    def bind(self, services: Any) -> None:
        """The app's services, for deposits and orders (set once built)."""
        self._services = services

    def today(self) -> date:
        return self._clock().date()

    # ---- reads -------------------------------------------------------------------------

    def list(self, principal: Principal) -> list[PlanView]:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            ids = [
                r["id"]
                for r in state.sql(
                    "SELECT id FROM invest_plans WHERE owner_id = ?"
                    " ORDER BY status = 'ended', created_at, id",
                    [principal.user_id],
                )
            ]
            return [self._view(state, runner.load_plan(state, i), full=False) for i in ids]

    def get(self, principal: Principal, plan_id: str) -> PlanView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return self._view(state, self._owned(state, principal, plan_id))

    def dates(self, principal: Principal, plan_id: str) -> list[PlanDateView]:
        """Every date of the plan, newest first, each with its list."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            rows = state.sql(
                "SELECT * FROM invest_plan_dates WHERE plan_id = ? ORDER BY due_date DESC",
                [plan_id],
            )
            lines = state.sql(
                "SELECT * FROM invest_plan_lines WHERE plan_id = ? ORDER BY ticker", [plan_id]
            )
        unit = plan.terms.currency
        by_date: dict[str, list[PlanBuyLineView]] = {}
        for line in lines:
            by_date.setdefault(line["due_date"], []).append(line_view(dict(line), unit))
        return [
            PlanDateView(
                due_date=date.fromisoformat(r["due_date"]),
                state=r["state"],
                reason=r["reason"],
                book=r["book"],
                answer=r["answer"],
                work_date=date.fromisoformat(r["work_date"]) if r["work_date"] else None,
                late_days=int(r["late_days"] or 0),
                money_choice=r["money_choice"],
                version=int(r["version"]),
                currency=unit,
                amount=float(r["amount"] or 0.0),
                carried_in=float(r["carried_in"] or 0.0),
                carried_out=r["carried_out"],
                lines=by_date.get(r["due_date"], []),
            )
            for r in rows
        ]

    def preview(self, principal: Principal, body: PlanPreviewAsk) -> PlanPreviewView:
        """What these terms would do, before they are saved. Nothing is
        written (REQ-LEAD-BUY-5, REQ-LEAD-COST-5)."""
        require(principal, Permission.READ)
        terms = _terms_of(body)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, body.plan_id) if body.plan_id else None
            account = self._portfolio(state, principal, body.portfolio_id)
            problems: list[str] = []
            try:
                self._check(state, account, terms, plan=plan)
            except (ConflictError, ValidationError) as exc:
                problems.append(str(exc))
            return previews.preview_terms(
                self._ctx,
                state,
                self._actions(state),
                self._services,
                account,
                terms,
                today=self.today(),
                plan=plan,
                problems=problems,
            )

    def rebalance(self, principal: Principal, plan_id: str) -> PlanRebalanceView:
        """The trades of a full rebalance of what the plan holds, with their
        cost and tax. Nothing is ordered (REQ-LEAD-BUY-6)."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            return previews.rebalance(
                self._ctx, state, self._actions(state), self._services, plan, self.today()
            )

    def replay(
        self,
        principal: Principal,
        plan_id: str,
        *,
        start: date | None = None,
        end: date | None = None,
        benchmark: str | None = None,
    ) -> PlanReplayView:
        """The plan's terms over past prices, beside the same deposits in
        cash and in ``benchmark``."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            return previews.replay(
                self._ctx, self._actions(state), plan, self.today(), start, end, benchmark
            )

    def strategy_replay(
        self,
        principal: Principal,
        plan_id: str,
        *,
        start: date | None = None,
        end: date | None = None,
        benchmark: str | None = None,
    ) -> BacktestRequest:
        """The backtest that replays a plan on a followed strategy with the
        plan's deposits (REQ-LEAD-SIM-4). The lab runs and counts it."""
        from stonks.app.buyable import BuyableService
        from stonks.app.plan_strategy_replay import strategy_replay_request

        require(principal, Permission.LAB_RUN)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            universe: list[str] = []
            if isinstance(plan.terms.target, StrategyTarget):
                universe = BuyableService(self._ctx).choices(state, plan.terms.target.strategy_id)
        return strategy_replay_request(
            plan.terms, universe, today=self.today(), start=start, end=end, benchmark=benchmark
        )

    # ---- writes ------------------------------------------------------------------------

    def create(self, principal: Principal, body: PlanCreate) -> PlanView:
        require(principal, Permission.PORTFOLIO_MANAGE)
        terms = _terms_of(body)
        with self._ctx.state() as state:
            account = self._portfolio(state, principal, body.portfolio_id)
            self._check(state, account, terms, plan=None)
            try:
                plan = create_plan(
                    state,
                    owner_id=principal.user_id,
                    portfolio_id=account.id,
                    terms=terms,
                    actor=principal.scope.actor,
                    today=self.today(),
                )
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
            return self._view(state, plan)

    def change(self, principal: Principal, plan_id: str, body: PlanTerms) -> PlanView:
        """New terms from the next due date. The old version stays."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            self._draft_only(state, principal, plan, body)
            return self._view(state, self._change(state, principal, plan, body))

    def _change(
        self, state: SqliteState, principal: Principal, plan: PlanRow, terms: PlanTerms
    ) -> PlanRow:
        account = self._portfolio(state, principal, plan.portfolio_id)
        self._check(state, account, terms, plan=plan)
        self._check_instruments(account, terms, plan)
        active = plan.status == "active"
        self._step_up(state, principal, plan, before=(plan.terms, active), after=(terms, active))
        try:
            return change_plan(
                state, plan.id, terms, actor=principal.scope.actor, today=self.today()
            )
        except ValueError as exc:
            raise ConflictError(str(exc)) from None

    def act(self, principal: Principal, plan_id: str, action: PlanAction) -> PlanView:
        """Pause, resume, skip the next date or end: one tap each."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            self._draft_only(state, principal, plan)
            return self._view(state, self._act(state, principal, plan, action))

    def _act(
        self, state: SqliteState, principal: Principal, plan: PlanRow, action: PlanAction
    ) -> PlanRow:
        actor, today = principal.scope.actor, self.today()
        try:
            if action == "skip":
                return skip_next(state, plan.id, actor=actor, today=today)
            if action == "resume":
                self._check_resume(state, principal, plan)
            return set_status(state, plan.id, action, actor=actor, today=today)
        except ValueError as exc:
            raise ConflictError(str(exc)) from None

    def mark(
        self, principal: Principal, plan_id: str, due: date, ticker: str, body: PlanLineMark
    ) -> PlanBuyLineView:
        """Mark one line of a list: done, changed or skipped (REQ-LEAD-MSG-2)."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        today = self.today()
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            unit = plan.terms.currency
            if body.currency is not None and body.currency != unit:
                raise ValidationError(
                    f"this plan is in {unit}. Type the price and the fee in {unit}"
                )
            try:
                # a split since the daily run counts too (REQ-LEAD-PLAN-12)
                runner.refresh_splits(state, self._actions(state), plan, today)
            except Exception as exc:  # the lake is busy: the last run's lines stand
                _log.warning("plans.splits_unread", plan_id=plan_id, error=type(exc).__name__)
            try:
                row = runner.mark_line(
                    state,
                    plan_id,
                    due,
                    ticker.upper(),
                    body.mark,
                    shares=body.shares,
                    price=body.price,
                    fee=body.fee,
                    counted=body.counted,
                    today=today,
                )
            except SplitQuestion as question:
                raise SplitQuestionError(question) from None
            except LookupError as exc:
                raise NotFoundError(str(exc)) from None
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
            self._audit(
                state,
                principal,
                plan,
                "plan.mark",
                {
                    "due_date": due.isoformat(),
                    "ticker": ticker.upper(),
                    **body.model_dump(),
                    "currency": unit,
                },
            )
        return line_view(row, unit)

    def answer(self, principal: Principal, plan_id: str, due: date, *, yes: bool) -> PlanDateView:
        """Yes or no to a paper list that asked first. At a broker the yes is
        the approval of the order tickets, with its second factor."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            self._draft_only(state, principal, plan)
            try:
                runner.answer_date(state, self._actions(state), plan_id, due, self.today(), yes=yes)
            except (ValueError, PlanStopped) as exc:
                raise ConflictError(str(exc)) from None
            details = {"due_date": due.isoformat(), "yes": yes}
            self._audit(state, principal, plan, "plan.answer", details)
        return self._date(principal, plan_id, due)

    def catch_up(self, principal: Principal, plan_id: str, due: date) -> PlanDateView:
        """Buy a missed date after all: one tap, once (REQ-LEAD-PLAN-6)."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            self._draft_only(state, principal, plan)
            try:
                runner.catch_up(state, self._actions(state), plan_id, due, self.today())
            except (ValueError, PlanWaits, PlanStopped) as exc:
                raise ConflictError(str(exc)) from None
            self._audit(state, principal, plan, "plan.catch_up", {"due_date": due.isoformat()})
        return self._date(principal, plan_id, due)

    def choose_money(
        self, principal: Principal, plan_id: str, due: date, choice: MissedChoice
    ) -> PlanDateView:
        """The answer to a date whose money never reached the broker: skip
        it, invest what arrived or wait longer (REQ-LEAD-CASH-4)."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            self._draft_only(state, principal, plan)
            try:
                runner.choose_money(state, self._actions(state), plan_id, due, self.today(), choice)
            except (ValueError, PlanWaits, PlanStopped) as exc:
                raise ConflictError(str(exc)) from None
            details = {"due_date": due.isoformat(), "choice": choice}
            self._audit(state, principal, plan, "plan.money_choice", details)
        return self._date(principal, plan_id, due)

    def set_whole_fund(
        self, principal: Principal, plan_id: str, ticker: str, *, yes: bool
    ) -> PlanView:
        """The person's one yes that a broad fund may be the whole of the
        plan, or its end (REQ-PORT-RULE-5, decision LEAD4). It lifts a limit,
        so only a signed-in person gives it, on paper too, and with real
        money after a fresh second factor. Taking it back needs neither."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        ticker, today = ticker.strip().upper(), self.today()
        actor = principal.scope.actor
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            if not yes:
                whole_fund.take_back(
                    state,
                    plan_id=plan.id,
                    portfolio_id=plan.portfolio_id,
                    ticker=ticker,
                    actor=actor,
                )
                return self._view(state, plan)
            who = DRAFT_ONLY.get(principal.via)
            if who is not None:
                raise DraftOnlyError(
                    f"{who} cannot say that one fund may be the whole plan. Do it in the app"
                )
            if plan.status == "ended":
                raise ConflictError("this plan has ended")
            if whole_fund.only_ticker(plan.terms) != ticker:
                raise ConflictError(f"{ticker} is not the only ticker of this plan's mix")
            if plan_book(state, plan.portfolio_id, plan.terms) == "real":
                require(principal, Permission.PLAN_RAISE)
            seen, _cap = self._actions(state).look_through(plan, ticker, today)
            if not seen.broad:
                raise ConflictError(f"{ticker} cannot be the whole plan: {seen.problem}")
            whole_fund.confirm(
                state,
                plan_id=plan.id,
                owner_id=plan.owner_id,
                portfolio_id=plan.portfolio_id,
                seen=seen,
                actor=actor,
            )
            return self._view(state, plan)

    def _date(self, principal: Principal, plan_id: str, due: date) -> PlanDateView:
        return next(d for d in self.dates(principal, plan_id) if d.due_date == due)

    # ---- drafts (REQ-LEAD-EASE-3) ----------------------------------------------------------

    def draft(self, principal: Principal, plan_id: str, body: PlanDraftCreate) -> PlanDraftView:
        """Propose a change. It does nothing until its owner applies it."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            if body.terms is not None:
                account = self._portfolio(state, principal, plan.portfolio_id)
                self._check(state, account, body.terms, plan=plan)
            try:
                made = drafts.write_draft(
                    state,
                    plan,
                    body.action,
                    body.terms,
                    created_by=DRAFT_ONLY.get(principal.via, "you"),
                    actor=principal.scope.actor,
                )
            except ValueError as exc:
                raise ConflictError(str(exc)) from None
        return _draft_view(made)

    def apply_draft(self, principal: Principal, plan_id: str, draft_id: str) -> PlanView:
        """Make a proposed change, as if the person typed it now: every
        check, and the second factor a real-money plan asks for."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            found = self._open_draft(state, plan, draft_id)
            self._draft_only(state, principal, plan, found.terms)
            if found.terms is not None:
                changed = self._change(state, principal, plan, found.terms)
            else:
                changed = self._act(state, principal, plan, found.action)  # type: ignore[arg-type]
            drafts.close_draft(state, plan, draft_id, "applied", actor=principal.scope.actor)
            return self._view(state, changed)

    def discard_draft(self, principal: Principal, plan_id: str, draft_id: str) -> PlanView:
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            self._open_draft(state, plan, draft_id)
            drafts.close_draft(state, plan, draft_id, "discarded", actor=principal.scope.actor)
            return self._view(state, plan)

    @staticmethod
    def _open_draft(state: SqliteState, plan: PlanRow, draft_id: str) -> drafts.Draft:
        try:
            found = drafts.get_draft(state, plan.id, draft_id)
        except LookupError as exc:
            raise NotFoundError(str(exc)) from None
        if found.status != "open":
            raise ConflictError(f"this change was {found.status} already")
        return found

    @staticmethod
    def _draft_only(
        state: SqliteState, principal: Principal, plan: PlanRow, terms: PlanTerms | None = None
    ) -> None:
        """Refuse a direct change from outside the app when the plan is about
        real money, before or after it: its own orders, or a list the person
        buys with their own."""
        who = DRAFT_ONLY.get(principal.via)
        if who is None:
            return
        books = {plan_book(state, plan.portfolio_id, t) for t in (plan.terms, terms) if t}
        if books & REAL_MONEY_BOOKS:
            _refuse_direct(who)

    # ---- the run -----------------------------------------------------------------------

    def run(self, principal: Principal | None = None, as_of: date | None = None) -> RunSummary:
        """Work every due plan date (the scheduler job). ``principal=None``
        is in-process."""
        if principal is not None:
            require(principal, Permission.OPERATIONS_RUN)
        day = as_of or self.today()
        with self._ctx.state() as state:
            self._rescale_tickets(state, day)
            return runner.run_plans(state, self._actions(state), day)

    def _rescale_tickets(self, state: SqliteState, day: date) -> None:
        """Waiting order tickets in new shares after a split (REQ-LEAD-PLAN-12)."""
        from stonks.production.ticket_splits import lake_split_reader, rescale_waiting_tickets

        try:
            rescale_waiting_tickets(state, lake_split_reader(self._ctx.lake), day)
        except Exception as exc:  # the submit job tries again before it sends
            _log.warning("plans.ticket_splits_failed", error=type(exc).__name__)

    def run_view(self, principal: Principal, as_of: date | None = None) -> PlanRunView:
        day = as_of or self.today()
        if day > self.today():
            raise ValidationError("a plan date is worked when it has come, never before")
        out = self.run(principal, day)
        return PlanRunView(
            as_of=day,
            plans=out.plans,
            worked=out.worked,
            skipped=out.skipped,
            missed=out.missed,
            waiting=out.waiting,
            failed=out.failed,
        )

    # ---- helpers -----------------------------------------------------------------------

    def _actions(self, state: SqliteState) -> AppPlanActions:
        return AppPlanActions(
            self._ctx, state, self._publish(state), self._services, day=self.today()
        )

    def _publish(self, state: SqliteState) -> Callable[[Event], Any]:
        if self._publisher is not None:
            return self._publisher(state)
        from stonks.notify.router import configured_router

        return configured_router(state).publish

    def _owned(self, state: SqliteState, principal: Principal, plan_id: str) -> PlanRow:
        rows = state.sql(
            "SELECT 1 FROM invest_plans WHERE id = ? AND owner_id = ?",
            [plan_id, principal.user_id],
        )
        if not rows:
            raise NotFoundError(f"no plan with id {plan_id!r}")
        return runner.load_plan(state, plan_id)

    @staticmethod
    def _portfolio(state: SqliteState, principal: Principal, portfolio_id: str) -> AccountPortfolio:
        try:
            account = owned_portfolio(state, principal.scope, portfolio_id)
        except NotFound as exc:
            raise NotFoundError(str(exc)) from None
        if account.status != "active":
            raise ConflictError(f"portfolio {account.id} is {account.status}")
        return account

    def _check(
        self,
        state: SqliteState,
        account: AccountPortfolio,
        terms: PlanTerms,
        *,
        plan: PlanRow | None,
    ) -> None:
        """The rules a plan's terms must meet on its portfolio."""
        if terms.acts != "remind":
            self._check_acts(state, account, terms)
        if terms.broker_plan and previews.broker_own_plan(state, account.id) is None:
            raise ConflictError(
                "this portfolio is not linked to a broker with a recurring plan of its own"
            )
        if isinstance(terms.target, MixTarget):
            self._check_mix(state, account, plan)
        elif isinstance(terms.target, StrategyTarget):
            self._check_strategy(state, account, terms, terms.target.strategy_id)
        # Only the step to the broker meets these. A plan that is there already
        # may always be lowered or changed, also while its link is down: each
        # date asks again before an order goes out.
        if terms.book == "broker" and (plan is None or plan.terms.book != "broker"):
            missing = self.broker_missing(state, account, plan)
            if missing:
                raise ConflictError(
                    "this plan cannot buy at your broker yet: " + ", ".join(missing)
                )
            if plan is None:
                # the step to real money is a change, so it always meets the
                # second factor, also where no paper days are asked for
                raise ConflictError(
                    "a new plan starts on paper or as reminders. Change it to buy at your"
                    " broker afterwards"
                )
        self._check_buyable(state, account, terms, plan)

    def _check_acts(self, state: SqliteState, account: AccountPortfolio, terms: PlanTerms) -> None:
        if account.kind != "broker" and trades_at_broker(
            self._ctx, state, account.id, account.kind
        ):
            raise ConflictError(
                "this portfolio trades real money or at the system's own broker, so a plan on it"
                " can only remind you. Use a portfolio of its own"
            )
        if terms.currency != account.base_currency.upper():
            raise ValidationError(
                f"a plan on this portfolio runs in its currency, {account.base_currency}"
            )

    @staticmethod
    def _check_mix(state: SqliteState, account: AccountPortfolio, plan: PlanRow | None) -> None:
        follows = follows_trading(state, account.id)
        if follows:
            raise ConflictError(
                "this portfolio follows strategies that trade ("
                + ", ".join(follows[:3])
                + "), and a portfolio is run by a plan or by followed strategies, never"
                " both. Use a portfolio of its own for the mix"
            )
        other = mix_plan_on(state, account.id, other_than=plan.id if plan else None)
        if other is not None:
            raise ConflictError(
                f"{runner.load_plan(state, other).label} runs this portfolio already."
                " Change that plan, or use a portfolio of its own"
            )

    @staticmethod
    def _check_strategy(
        state: SqliteState, account: AccountPortfolio, terms: PlanTerms, strategy_id: str
    ) -> None:
        modes = ("paper", "approve", "auto")
        if terms.acts == "remind":
            modes = ("notify", *modes)
        elif account.kind == "broker":
            modes = ("paper",)  # its paper follow trades in the paper account
        marks = ",".join("?" for _ in modes)
        rows = state.sql(
            f"SELECT 1 FROM subscriptions WHERE portfolio_id = ? AND strategy_id = ?"
            f" AND enabled = 1 AND mode IN ({marks}) LIMIT 1",
            [account.id, strategy_id, *modes],
        )
        if not rows:
            raise ConflictError(
                f"this portfolio does not follow {strategy_id}"
                + (" on paper" if modes == ("paper",) else "")
                + ". Follow it there first, and the plan adds money for it to invest"
            )

    def _check_buyable(
        self,
        state: SqliteState,
        account: AccountPortfolio,
        terms: PlanTerms,
        plan: PlanRow | None,
    ) -> None:
        """REQ-LEAD-COST-5: a plan with real money takes only what the
        account may buy. On paper the page only says so. A ticker the plan
        stopped buying already (REQ-LEAD-PLAN-11) does not hold up its
        other changes: nothing of it is bought."""
        if plan_book(state, account.id, terms) == "paper":
            return
        blocked = []
        try:
            tickers = (
                terms.tickers
                if isinstance(terms.target, MixTarget)
                else self._services.buyable.choices(state, terms.target.strategy_id)
                if self._services is not None
                else []
            )
            with self._ctx.lake() as lake:
                blocked = blocked_tickers(state, lake, account.id, tickers, self.today()) or []
            if plan is not None and isinstance(terms.target, MixTarget):
                stopped = open_stops(state, plan.id).keys() & set(plan.terms.tickers)
                blocked = [b for b in blocked if b.ticker not in stopped]
        except NotFoundError:
            raise
        except Exception as exc:
            # a reminder may be saved, an order at a broker may not go unchecked
            _log.warning("plans.buyable_unread", error=type(exc).__name__)
            if terms.book == "broker":
                raise ConflictError(
                    "what your account may buy could not be checked now. Try again"
                ) from None
        if blocked:
            raise ConflictError(
                refusal(blocked) + ". A plan with real money takes only what you may buy"
            )

    def _check_instruments(
        self, account: AccountPortfolio, terms: PlanTerms, plan: PlanRow
    ) -> None:
        """Ask the broker about each ticker that is new to it, and refuse one
        it offers only as a derivative (REQ-LEAD-BUY-8). This opens the
        broker, so it runs when a change is saved, never for a page."""
        if terms.book != "broker" or not isinstance(terms.target, MixTarget):
            return
        there = set(plan.terms.tickers) if plan.terms.book == "broker" else set()
        fresh = sorted(set(terms.tickers) - there)
        if not fresh or self._services is None:
            return
        try:
            found = self._services.execution.plan_instruments(account.id, fresh)
        except Exception as exc:
            _log.warning("plans.instruments_unread", error=type(exc).__name__)
            raise ConflictError(
                "your broker did not say what it offers for this mix. Try again"
            ) from None
        refused = [f"{t}: {i.reason}" for t, i in sorted(found.items()) if not i.allowed]
        if refused:
            raise ConflictError("this plan cannot buy at your broker: " + ". ".join(refused))

    def broker_missing(
        self, state: SqliteState, account: AccountPortfolio, plan: PlanRow | None
    ) -> list[str]:
        """What is left before the plan may buy at the portfolio's broker."""
        from stonks.accounts.real_money import real_money_blockers
        from stonks.accounts.subscriptions import connection_blockers

        if account.kind != "broker":
            return ["the portfolio is simulated. Use one linked to your broker"]
        need = self._ctx.settings.production.live.stages.min_paper_days
        have = paper_days(state, plan.id) if plan is not None else 0
        out: list[str] = []
        if have < need:
            out.append(f"{have} of {need} paper days done")
        if not stage_sends(state, account.id):
            out.append("the portfolio's live stage sends no orders yet (its Go live tab)")
        out += connection_blockers(state, account)
        out += real_money_blockers(state, account.owner_id)
        return out

    def _step_up(
        self,
        state: SqliteState,
        principal: Principal,
        plan: PlanRow,
        *,
        before: tuple[PlanTerms, bool],
        after: tuple[PlanTerms, bool],
    ) -> None:
        """Ask for a fresh second factor when more real money is at stake
        (REQ-LEAD-PLAN-8). A plan that did not trade real money before
        counts as a new one."""

        def snap(terms: PlanTerms, active: bool) -> PlanSnapshot:
            target = terms.target
            return PlanSnapshot(
                portfolio_id=plan.portfolio_id,
                amount=terms.amount,
                currency=terms.currency,
                cadence=terms.cadence,
                target=target.weights if isinstance(target, MixTarget) else target.strategy_id,
                acts=terms.acts,
                active=active,
            )

        now_real = plan_book(state, plan.portfolio_id, after[0]) == "real"
        was_real = plan_book(state, plan.portfolio_id, before[0]) == "real"
        reasons = require_plan_change(
            principal,
            snap(*before) if was_real else None,
            snap(*after),
            real_money=now_real,
        )
        if reasons:
            self._audit(state, principal, plan, "plan.step_up", {"reasons": list(reasons)})

    def _check_resume(self, state: SqliteState, principal: Principal, plan: PlanRow) -> None:
        """A mix plan resumes only while no strategy trades in its portfolio,
        and one at a broker only while it may still order there."""
        if isinstance(plan.terms.target, MixTarget) and follows_trading(state, plan.portfolio_id):
            raise ConflictError(
                "strategies now trade in this portfolio, and a portfolio is run by a plan or by"
                " followed strategies, never both"
            )
        if plan.terms.book == "broker":
            account = self._portfolio(state, principal, plan.portfolio_id)
            missing = self.broker_missing(state, account, plan)
            if missing:
                raise ConflictError(
                    "this plan cannot buy at your broker now: " + ", ".join(missing)
                )
        self._step_up(state, principal, plan, before=(plan.terms, False), after=(plan.terms, True))

    @staticmethod
    def _audit(
        state: SqliteState,
        principal: Principal,
        plan: PlanRow,
        action: str,
        details: Mapping[str, Any],
    ) -> None:
        from stonks.accounts.audit import AuditLog

        with state.transaction():
            AuditLog(state).record(
                principal.scope.actor,
                action,
                "plan",
                plan.id,
                portfolio_id=plan.portfolio_id,
                details=dict(details),
            )

    # ---- the view ----------------------------------------------------------------------

    def _view(self, state: SqliteState, plan: PlanRow, *, full: bool = True) -> PlanView:
        """The plan. ``full`` adds what the next date buys, the drift and the
        way to a broker, which read the lake."""
        row = state.sql("SELECT * FROM invest_plans WHERE id = ?", [plan.id])[0]
        names = state.sql(
            "SELECT name, kind, owner_id FROM portfolios WHERE id = ?", [plan.portfolio_id]
        )
        book = plan_book(state, plan.portfolio_id, plan.terms)
        carried = runner.carried(state, plan.id, book)
        actions = self._actions(state)
        nxt: PlanNextView | None = None
        drift = None
        broker: PlanBrokerPath | None = None
        whole: PlanWholeFundView | None = None
        own: PlanOwnPlanView | None = None
        cost = self._cost(state, plan, book) if full else None
        if plan.status != "ended":
            versions, today = runner.versions(state, plan.id), self.today()
            due = runner.next_date(state, plan, versions, today)
            if due is not None:
                terms = runner.terms_on(plan, versions, due)
                nxt = PlanNextView(
                    due_date=due,
                    trade_date=max(today, runner.ready_day(terms, due, actions)),
                    skipped=plan.skip_date == due,
                    currency=terms.currency,
                    amount=terms.amount,
                    carried=carried,
                    standing_order_by=previews.standing_order_by(
                        plan_book(state, plan.portfolio_id, terms), terms, due, actions
                    ),
                )
                if full:
                    nxt = previews.next_lines(self._ctx, state, actions, plan, terms, nxt, today)
            if full:
                drift = previews.drift_view(self._ctx, state, actions, plan, self.today())
                broker = self._broker_path(state, plan)
                whole = previews.whole_fund_view(state, actions, plan, self.today())
                own = previews.own_plan_view(state, actions, plan, self.today())
        kept = runner.reserved(state, plan.id, book)
        return PlanView(
            id=plan.id,
            portfolio_id=plan.portfolio_id,
            portfolio_name=names[0]["name"] if names else None,
            status=plan.status,
            version=plan.version,
            terms=plan.terms,
            next_book=book,
            money="real" if book in REAL_MONEY_BOOKS else "paper",
            skip_date=plan.skip_date,
            currency=plan.terms.currency,
            carried=carried,
            holdings=runner.holdings(state, plan.id, book),
            next=nxt,
            stops=[
                PlanStopView(
                    ticker=s.ticker,
                    kind=s.kind,
                    reason=s.reason,
                    since=s.since,
                    kept=kept.get(s.ticker, 0.0),
                )
                for s in open_stops(state, plan.id).values()
            ],
            halts=self._halts(state, plan),
            drift=drift,
            broker=broker,
            totals=plan_costs.totals_view(state, plan, book),
            cost=cost,
            whole_fund=whole,
            own_plan=own,
            drafts=[_draft_view(d) for d in drafts.open_drafts(state, plan.id)],
            created_at=aware(row["created_at"]),
            updated_at=aware(row["updated_at"]),
        )

    @staticmethod
    def _cost(state: SqliteState, plan: PlanRow, book: PlanBook) -> PlanCostView | None:
        dates = state.sql("SELECT * FROM invest_plan_dates WHERE plan_id = ?", [plan.id])
        lines = state.sql("SELECT * FROM invest_plan_lines WHERE plan_id = ?", [plan.id])
        return plan_costs.cost_view(plan, book, [dict(d) for d in dates], lines)

    def _halts(self, state: SqliteState, plan: PlanRow) -> list[str]:
        """The halts that stop a plan's own buys (decision LEAD4: the
        drawdown halt stops them too, and the plan page says so)."""
        from stonks.production.halts import active_halts

        if plan.terms.acts == "remind" or plan.status == "ended":
            return []
        halts = active_halts(
            state, self.today(), portfolio_id=plan.portfolio_id, user_id=plan.owner_id
        )
        return [h.reason for h in halts]

    def _broker_path(self, state: SqliteState, plan: PlanRow) -> PlanBrokerPath | None:
        """What a mix plan beside a broker still needs to buy there."""
        if not isinstance(plan.terms.target, MixTarget):
            return None
        from stonks.accounts import Scope
        from stonks.production.live.stages import REAL_MONEY, get_stage

        try:
            account = owned_portfolio(state, Scope.service("plans"), plan.portfolio_id)
        except NotFound:
            return None
        if account.kind != "broker":
            return None
        return PlanBrokerPath(
            paper_days=paper_days(state, plan.id),
            paper_days_needed=self._ctx.settings.production.live.stages.min_paper_days,
            missing=self.broker_missing(state, account, plan),
            live=get_stage(state, account.id) in REAL_MONEY,
        )


def _refuse_direct(who: str) -> NoReturn:
    raise DraftOnlyError(
        f"this plan is about real money, so {who} can only draft a change. Send it as a draft,"
        " and apply it in the app"
    )


def _terms_of(body: PlanCreate) -> PlanTerms:
    return PlanTerms.model_validate(body.model_dump(exclude={"portfolio_id", "plan_id"}))


def _draft_view(d: drafts.Draft) -> PlanDraftView:
    return PlanDraftView(
        id=d.id,
        plan_id=d.plan_id,
        action=d.action,
        terms=d.terms,
        status=d.status,
        created_by=d.created_by,
        created_at=aware(d.created_at),
    )
