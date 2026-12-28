"""PlanService: regular investing plans (Gap 2 of docs/requirements/lead.md).

A plan puts a set amount into one of your portfolios on a schedule
(:mod:`stonks.plans`). This service is the one door for the API and the
scheduler:

- Every call is scoped to the caller: another person's plan reads as
  missing (404), admins included.
- Reading needs ``data.read``. Creating, changing, pausing, skipping,
  ending, marking a list and buying a missed date need ``portfolio.manage``,
  like deposits.
- A plan on a fixed mix runs a portfolio alone (REQ-LEAD-PLAN-9): a
  portfolio that follows strategies which trade takes none, and a second
  mix plan on one portfolio is refused. A plan on a strategy needs the
  portfolio to follow that strategy.
- ``simulated`` plans need a simulated portfolio in the plan's currency.
  Their deposit goes through :class:`~stonks.app.cash_flows.CashFlowService`
  and their buys through
  :class:`~stonks.app.manual_orders.ManualOrdersService`, so every check a
  deposit or an order passes, a plan passes too.
- ``remind`` plans move no money. The person buys at their own broker
  with their own money and marks each line (REQ-LEAD-MSG-2).
- Running every due plan (``run``) is an operator action
  (``operations.run``), used by the scheduler.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, Scope, owned_portfolio
from stonks.accounts import Portfolio as AccountPortfolio
from stonks.app.context import AppContext
from stonks.app.drain_gates import OrderHeld
from stonks.app.errors import (
    BusyError,
    ConflictError,
    LakeUnavailableError,
    NotFoundError,
    ValidationError,
)
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.notify.events import Event
from stonks.plans import runner
from stonks.plans.guard import follows_trading, mix_plan_on
from stonks.plans.runner import Fill, PlanRow, PlanStopped, PlanWaits, RunSummary, Splits
from stonks.plans.schedule import open_day
from stonks.plans.sizing import REASONS, size_lines
from stonks.plans.store import change_plan, create_plan, set_status, skip_next
from stonks.plans.terms import MixTarget, PlanTerms, StrategyTarget
from stonks.scheduling.calendar import (
    MarketCalendar,
    UnknownCalendarError,
    calendar_for_ticker,
    get_calendar,
)
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.plans")

#: Prices are read however old: each line shows the date of its price.
_ANY_AGE_DAYS = 36_500

#: The share of the amount above which the fee estimate warns.
FEE_WARN_SHARE = 0.01

PlanAction = Literal["pause", "resume", "skip", "end"]


class PlanCreate(PlanTerms):
    """A new plan: its terms and the portfolio it puts money into."""

    portfolio_id: str = Field(min_length=1, max_length=64)


class PlanBuyLineView(BaseModel):
    ticker: str
    currency: str = Field(description="The currency of every money figure here, the plan's.")
    trade_date: date = Field(description="The open day of the ticker's exchange for the date.")
    shares: float = Field(description="About how many whole shares to buy.")
    money: float = Field(description="The money of the line, in the plan's currency.")
    price: float | None = Field(description="The price the shares were worked out at.")
    price_date: date | None = Field(description="The date of that price.")
    reason: str | None = Field(default=None, description="Why the line buys nothing.")
    status: Literal["open", "done", "changed", "skipped", "ordered", "refused"]
    entered_by_you: bool = Field(
        default=False,
        description="The person typed what they bought. Their own record, never a Stonks fill.",
    )
    entered_shares: float | None = None
    entered_price: float | None = None
    entered_fee: float | None = None
    entered_at: UtcDatetime | None = None
    order_client_id: str | None = Field(
        default=None, description="The order of a simulated portfolio for the line."
    )
    filled_shares: float | None = None
    fill_price: float | None = None
    note: str | None = None


class PlanDateView(BaseModel):
    due_date: date
    state: Literal["working", "bought", "reminded", "carried", "skipped", "missed"]
    reason: str | None = None
    work_date: date | None = None
    late_days: int = 0
    version: int
    currency: str = Field(description="The currency of every money figure here, the plan's.")
    amount: float = Field(description="The plan's amount put in on this date.")
    carried_in: float = Field(description="What earlier dates carried into this one.")
    carried_out: float | None = Field(default=None, description="What the plan carries after it.")
    lines: list[PlanBuyLineView] = Field(default_factory=list)


class PlanNextView(BaseModel):
    """What the next date will do, worked out with today's prices."""

    due_date: date = Field(description="The next due date.")
    trade_date: date = Field(description="The day it is worked: the next open day of the tickers.")
    skipped: bool = Field(description="You chose to skip this date.")
    currency: str = Field(description="The currency of every money figure here, the plan's.")
    amount: float
    carried: float = Field(description="Money earlier dates carry into it.")
    lines: list[PlanBuyLineView] = Field(default_factory=list)
    estimated_fees: float | None = Field(
        default=None, description="The cost model's fees and spread for the listed buys."
    )
    fee_share: float | None = Field(default=None, description="estimated_fees over the amount.")
    fee_warning: bool = Field(default=False, description="The fees are above 1% of the amount.")


class PlanView(BaseModel):
    id: str
    portfolio_id: str
    portfolio_name: str | None = None
    status: Literal["active", "paused", "ended"]
    version: int
    terms: PlanTerms
    money: Literal["paper", "real"] = Field(
        description="paper: a simulated portfolio, no real money moves. real: you buy at your"
        " own broker with your own money."
    )
    skip_date: date | None = None
    carried: float = Field(description="What the plan carries into its next date.")
    holdings: dict[str, float] = Field(
        default_factory=dict, description="Shares the plan bought so far, per ticker."
    )
    next: PlanNextView | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class PlanLineMark(BaseModel):
    """What you did with one line of a list."""

    model_config = ConfigDict(extra="forbid")

    mark: Literal["done", "changed", "skipped"]
    shares: float | None = Field(
        default=None,
        gt=0,
        le=1e9,
        description="Shares bought (changed; done defaults to the list).",
    )
    price: float | None = Field(default=None, gt=0, le=1e9, description="The price you paid.")
    fee: float | None = Field(default=None, ge=0, le=1e9, description="The fee you paid.")
    currency: str | None = Field(
        default=None,
        pattern=r"^[A-Z]{3}$",
        description="The currency of price and fee. It must be the plan's, which is the default.",
    )


class PlanRunView(BaseModel):
    as_of: date
    plans: int
    worked: int
    skipped: int
    missed: int
    waiting: int
    failed: int


def _aware(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _line_view(row: Mapping[str, Any], currency: str) -> PlanBuyLineView:
    entered = row["status"] in ("done", "changed")
    return PlanBuyLineView(
        ticker=row["ticker"],
        currency=currency,
        trade_date=date.fromisoformat(row["trade_date"]),
        shares=float(row["shares"] or 0.0),
        money=float(row["money"] or 0.0),
        price=row["price"],
        price_date=date.fromisoformat(row["price_date"]) if row["price_date"] else None,
        reason=REASONS.get(row["reason"]) if row["reason"] else None,
        status=row["status"],
        entered_by_you=entered,
        entered_shares=row["entered_shares"] if entered else None,
        entered_price=row["entered_price"] if entered else None,
        entered_fee=row["entered_fee"] if entered else None,
        entered_at=_aware(row["entered_at"]) if entered and row["entered_at"] else None,
        order_client_id=row["order_client_id"],
        filled_shares=row["filled_shares"],
        fill_price=row["fill_price"],
        note=row["note"],
    )


class AppPlanActions:
    """The real :class:`~stonks.plans.runner.PlanActions`: the lake's closes,
    the cash flow service, the manual order service and the notification
    router."""

    def __init__(
        self,
        context: AppContext,
        state: SqliteState,
        publish: Callable[[Event], Any],
        services: Any | None = None,
    ) -> None:
        self._ctx = context
        self._state = state
        self._publish = publish
        self._services = services

    def prices(
        self, tickers: Sequence[str], day: date, currency: str
    ) -> Mapping[str, tuple[float, date]]:
        from stonks.fx import load_fx_rates
        from stonks.fx.units import instrument_currencies
        from stonks.production.prices import load_prices

        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            book = load_prices(lake, [], list(tickers), day, max_staleness_days=_ANY_AGE_DAYS)
            units = instrument_currencies(lake, set(tickers))
            needed = {u for u in units.values() if u and u != currency}
            rates = load_fx_rates(lake, needed | {currency}, end=day) if needed else None
        out: dict[str, tuple[float, date]] = {}
        for ticker, price in book.prices.items():
            unit = units.get(ticker)
            # A ticker with no stored currency is sized as the portfolio
            # pipeline sizes it: in the book's own currency (fx.book).
            if unit is not None and unit != currency:
                rate = rates.rate(unit, currency, day) if rates is not None else None
                if rate is None:
                    continue  # no rate: never guessed, the line says so
                price *= rate
            out[ticker] = (price, book.bar_dates.get(ticker, day))
        return out

    def splits(self, tickers: Sequence[str]) -> Splits:
        from stonks.core.corporate_actions import Split
        from stonks.production.corporate_actions import load_corporate_actions

        with self._ctx.lake() as lake:
            events = load_corporate_actions(lake, tickers)
        return {
            t: [(e.ex_date, e.ratio) for e in events.for_ticker(t) if isinstance(e, Split)]
            for t in tickers
        }

    def deposit(self, plan: PlanRow, due: date, amount: float, day: date) -> int:
        """The date's deposit, made by the plan for its owner through
        :meth:`~stonks.app.cash_flows.CashFlowService.record_for_plan`,
        which writes it at most once per plan and date (REQ-LEAD-CASH-2).
        A trading run that is still working leaves the date for the next run."""
        from stonks.accounts import Role
        from stonks.app.cash_flows import CashFlowService

        self._simulated_only(plan)
        users = self._state.sql("SELECT role FROM users WHERE id = ?", [plan.owner_id])
        if not users:
            raise LookupError(f"the owner of plan {plan.id} is gone")
        owner = Scope(user_id=plan.owner_id, role=Role(users[0]["role"]))
        done = CashFlowService(self._ctx).record_for_plan(
            owner,
            plan.portfolio_id,
            plan_id=plan.id,
            due=due,
            amount=amount,
            currency=plan.terms.currency,
            flow_date=day,
        )
        if done.flow is None:
            raise PlanWaits("a trading run is working; the date is worked at the next run")
        return int(done.flow.id or 0)

    def buy(self, plan: PlanRow, due: date, ticker: str, shares: float, day: date) -> Fill:
        """The buy goes through the manual order path with every rule and
        halt. A large manual order asks the person to type its amount back
        (REQ-PORT-PRE-14): the person set this one when they saved the plan,
        and it is never for more than the date's list, so the plan confirms
        it. The fill price comes back in the plan's currency."""
        from stonks.app.manual_orders import LargeOrderUnconfirmedError, ManualOrderRequest

        if self._services is None:
            raise RuntimeError("buying needs the app's order service")
        self._simulated_only(plan)
        if self._state.sql("SELECT 1 FROM tick_runs WHERE status = 'running' LIMIT 1"):
            raise PlanWaits("a trading run is working; the date is worked at the next run")
        place = self._services.manual_orders.place
        who = Scope.service("plans")
        order = ManualOrderRequest(
            portfolio_id=plan.portfolio_id,
            ticker=ticker,
            side="buy",
            quantity=shares,
            reason=f"Regular investing: {plan.label}, date {due.isoformat()}",
            client_id=runner.plan_client_key(plan.id, due, ticker),
            # A limit that leaves room for less buys less, and the rest
            # of the money is carried.
            allow_reduce=True,
        )
        try:
            try:
                result = place(who, order)
            except LargeOrderUnconfirmedError as exc:
                amount = exc.large.notional
                result = place(who, order.model_copy(update={"confirm_amount": amount}))
        except (OrderHeld, BusyError, LakeUnavailableError) as exc:
            raise PlanWaits(str(exc)) from None
        if result.status in ("filled", "partially_filled"):
            price = self._in_plan_currency(
                result.fill_price, result.currency, plan.terms.currency, day
            )
            return Fill("filled", result.client_id, float(result.filled_quantity), price)
        return Fill("refused", result.client_id, reason=result.reason or result.status)

    def _in_plan_currency(
        self, price: float | None, unit: str | None, currency: str, day: date
    ) -> float | None:
        """A fill's price, which is in the instrument's currency, in the
        plan's. ``None`` when no rate gives it now: the order is out, so
        this never fails."""
        from stonks.fx import load_fx_rates

        if price is None or unit is None or unit == currency:
            return price
        try:
            with self._ctx.lake() as lake:
                rate = load_fx_rates(lake, {unit, currency}, end=day).rate(unit, currency, day)
        except Exception as exc:
            _log.warning("plans.fill_price.no_rate", unit=unit, error=type(exc).__name__)
            return None
        return price * rate if rate is not None else None

    def _simulated_only(self, plan: PlanRow) -> None:
        """Checked again on every date: a portfolio can move to a broker or
        to real money after its plan was made, and a plan never follows it."""
        rows = self._state.sql("SELECT kind FROM portfolios WHERE id = ?", [plan.portfolio_id])
        kind = str(rows[0]["kind"]) if rows else ""
        if not rows or trades_at_broker(self._ctx, self._state, plan.portfolio_id, kind):
            raise PlanStopped("the plan's portfolio is no longer simulated")

    def publish(self, event: Event) -> None:
        self._publish(event)

    def calendar(self, ticker: str | None) -> MarketCalendar:
        if ticker is not None:
            try:
                return calendar_for_ticker(ticker)
            except (UnknownCalendarError, ValueError):
                pass
        return get_calendar("XNYS")


def trades_at_broker(ctx: AppContext, state: SqliteState, portfolio_id: str, kind: str) -> bool:
    """Whether orders of a portfolio go to a broker or trade real money: a
    broker portfolio, a real-money live stage, or the default portfolio while
    the installation trades it at a broker."""
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
    from stonks.production.live.stages import REAL_MONEY, get_stage

    return (
        kind == "broker"
        or get_stage(state, portfolio_id) in REAL_MONEY
        or (portfolio_id == DEFAULT_PORTFOLIO_ID and ctx.settings.brokers.kind != "simulated")
    )


class PlanService:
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
            return [self._view(state, runner.load_plan(state, i), preview=False) for i in ids]

    def get(self, principal: Principal, plan_id: str) -> PlanView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return self._view(state, self._owned(state, principal, plan_id), preview=True)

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
            by_date.setdefault(line["due_date"], []).append(_line_view(dict(line), unit))
        return [
            PlanDateView(
                due_date=date.fromisoformat(r["due_date"]),
                state=r["state"],
                reason=r["reason"],
                work_date=date.fromisoformat(r["work_date"]) if r["work_date"] else None,
                late_days=int(r["late_days"] or 0),
                version=int(r["version"]),
                currency=unit,
                amount=float(r["amount"] or 0.0),
                carried_in=float(r["carried_in"] or 0.0),
                carried_out=r["carried_out"],
                lines=by_date.get(r["due_date"], []),
            )
            for r in rows
        ]

    # ---- writes ------------------------------------------------------------------------

    def create(self, principal: Principal, body: PlanCreate) -> PlanView:
        require(principal, Permission.PORTFOLIO_MANAGE)
        terms = PlanTerms.model_validate(body.model_dump(exclude={"portfolio_id"}))
        with self._ctx.state() as state:
            account = self._portfolio(state, principal, body.portfolio_id)
            self._check(state, account, terms, plan_id=None)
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
            return self._view(state, plan, preview=True)

    def change(self, principal: Principal, plan_id: str, body: PlanTerms) -> PlanView:
        """New terms from the next due date. The old version stays."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            account = self._portfolio(state, principal, plan.portfolio_id)
            self._check(state, account, body, plan_id=plan.id)
            try:
                plan = change_plan(
                    state, plan.id, body, actor=principal.scope.actor, today=self.today()
                )
            except ValueError as exc:
                raise ConflictError(str(exc)) from None
            return self._view(state, plan, preview=True)

    def act(self, principal: Principal, plan_id: str, action: PlanAction) -> PlanView:
        """Pause, resume, skip the next date or end: one tap each."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            plan = self._owned(state, principal, plan_id)
            actor, today = principal.scope.actor, self.today()
            try:
                if action == "skip":
                    plan = skip_next(state, plan.id, actor=actor, today=today)
                else:
                    if action == "resume":
                        self._check_resume(state, plan)
                    plan = set_status(state, plan.id, action, actor=actor, today=today)
            except ValueError as exc:
                raise ConflictError(str(exc)) from None
            return self._view(state, plan, preview=True)

    def mark(
        self, principal: Principal, plan_id: str, due: date, ticker: str, body: PlanLineMark
    ) -> PlanBuyLineView:
        """Mark one line of a list: done, changed or skipped (REQ-LEAD-MSG-2)."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            unit = self._owned(state, principal, plan_id).terms.currency
            if body.currency is not None and body.currency != unit:
                raise ValidationError(
                    f"this plan is in {unit}: type the price and the fee in {unit}"
                )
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
                )
            except LookupError as exc:
                raise NotFoundError(str(exc)) from None
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
            self._audit(
                state,
                principal,
                plan_id,
                "plan.mark",
                {
                    "due_date": due.isoformat(),
                    "ticker": ticker.upper(),
                    **body.model_dump(),
                    "currency": unit,
                },
            )
        return _line_view(row, unit)

    def catch_up(self, principal: Principal, plan_id: str, due: date) -> PlanDateView:
        """Buy a missed date after all: one tap, once (REQ-LEAD-PLAN-6)."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            self._owned(state, principal, plan_id)
            actions = self._actions(state)
            try:
                runner.catch_up(state, actions, plan_id, due, self.today())
            except (ValueError, PlanWaits, PlanStopped) as exc:
                raise ConflictError(str(exc)) from None
            self._audit(state, principal, plan_id, "plan.catch_up", {"due_date": due.isoformat()})
        return next(d for d in self.dates(principal, plan_id) if d.due_date == due)

    # ---- the run -----------------------------------------------------------------------

    def run(self, principal: Principal | None = None, as_of: date | None = None) -> RunSummary:
        """Work every due plan date (the scheduler job). ``principal=None``
        is in-process."""
        if principal is not None:
            require(principal, Permission.OPERATIONS_RUN)
        day = as_of or self.today()
        with self._ctx.state() as state:
            return runner.run_plans(state, self._actions(state), day)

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
        return AppPlanActions(self._ctx, state, self._publish(state), self._services)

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
        plan_id: str | None,
    ) -> None:
        """The rules a plan's terms must meet on its portfolio."""
        if terms.runs_as == "simulated":
            if trades_at_broker(self._ctx, state, account.id, account.kind):
                raise ConflictError(
                    "a plan runs on a simulated portfolio, or as reminders on a portfolio at a"
                    " broker; choose reminders for this one"
                )
            if terms.currency != account.base_currency.upper():
                raise ValidationError(
                    f"a plan on this portfolio runs in its currency, {account.base_currency}"
                )
        if isinstance(terms.target, MixTarget):
            follows = follows_trading(state, account.id)
            if follows:
                raise ConflictError(
                    "this portfolio follows strategies that trade ("
                    + ", ".join(follows[:3])
                    + "), and a portfolio is run by a plan or by followed strategies, never"
                    " both. Use a portfolio of its own for the mix"
                )
            other = mix_plan_on(state, account.id, other_than=plan_id)
            if other is not None:
                raise ConflictError(
                    f"another fixed mix plan runs this portfolio ({other}); change that plan,"
                    " or use a portfolio of its own"
                )
        elif isinstance(terms.target, StrategyTarget):
            modes = (
                ("paper", "approve", "auto")
                if terms.runs_as == "simulated"
                else ("notify", "paper", "approve", "auto")
            )
            marks = ",".join("?" for _ in modes)
            rows = state.sql(
                f"SELECT 1 FROM subscriptions WHERE portfolio_id = ? AND strategy_id = ?"
                f" AND enabled = 1 AND mode IN ({marks}) LIMIT 1",
                [account.id, terms.target.strategy_id, *modes],
            )
            if not rows:
                raise ConflictError(
                    f"this portfolio does not follow {terms.target.strategy_id}; follow it there"
                    " first, and the plan adds money for it to invest"
                )

    def _check_resume(self, state: SqliteState, plan: PlanRow) -> None:
        """A mix plan resumes only while no strategy trades in its portfolio."""
        if isinstance(plan.terms.target, MixTarget) and follows_trading(state, plan.portfolio_id):
            raise ConflictError(
                "strategies now trade in this portfolio, and a portfolio is run by a plan or by"
                " followed strategies, never both"
            )

    @staticmethod
    def _audit(
        state: SqliteState,
        principal: Principal,
        plan_id: str,
        action: str,
        details: Mapping[str, Any],
    ) -> None:
        from stonks.accounts.audit import AuditLog

        portfolio = state.sql("SELECT portfolio_id FROM invest_plans WHERE id = ?", [plan_id])
        with state.transaction():
            AuditLog(state).record(
                principal.scope.actor,
                action,
                "plan",
                plan_id,
                portfolio_id=portfolio[0]["portfolio_id"] if portfolio else None,
                details=dict(details),
            )

    def _view(self, state: SqliteState, plan: PlanRow, *, preview: bool) -> PlanView:
        row = state.sql("SELECT * FROM invest_plans WHERE id = ?", [plan.id])[0]
        names = state.sql("SELECT name FROM portfolios WHERE id = ?", [plan.portfolio_id])
        carried = runner.carried(state, plan.id)
        held = self._held(state, plan) if preview else runner.holdings(state, plan.id)
        nxt = self._next(state, plan, carried, held) if preview else None
        if not preview and plan.status != "ended":
            versions, today = runner.versions(state, plan.id), self.today()
            due = runner.next_date(state, plan, versions, today)
            if due is not None:
                terms = runner.terms_on(plan, versions, due)
                nxt = PlanNextView(
                    due_date=due,
                    trade_date=max(today, runner.ready_day(terms, due, self._actions(state))),
                    skipped=plan.skip_date == due,
                    currency=terms.currency,
                    amount=terms.amount,
                    carried=carried,
                )
        return PlanView(
            id=plan.id,
            portfolio_id=plan.portfolio_id,
            portfolio_name=names[0]["name"] if names else None,
            status=plan.status,
            version=plan.version,
            terms=plan.terms,
            money="paper" if plan.terms.runs_as == "simulated" else "real",
            skip_date=plan.skip_date,
            carried=carried,
            holdings=held,
            next=nxt,
            created_at=_aware(row["created_at"]),
            updated_at=_aware(row["updated_at"]),
        )

    def _held(self, state: SqliteState, plan: PlanRow) -> dict[str, float]:
        """What the plan bought, in today's shares after every split. A lake
        that cannot answer gives them as they were bought."""
        held = runner.holdings(state, plan.id)
        if not held:
            return held
        try:
            splits = self._actions(state).splits(sorted(held))
        except Exception as exc:  # the page still shows what was bought
            _log.warning("plans.holdings.no_splits", plan_id=plan.id, error=type(exc).__name__)
            return held
        return runner.holdings(state, plan.id, splits, self.today())

    def _next(
        self, state: SqliteState, plan: PlanRow, carried: float, held: Mapping[str, float]
    ) -> PlanNextView | None:
        """The next date with what it would buy at today's prices
        (REQ-LEAD-EASE-2). A lake that cannot answer leaves the list out."""
        if plan.status == "ended":
            return None
        today = self.today()
        versions = runner.versions(state, plan.id)
        due = runner.next_date(state, plan, versions, today)
        if due is None:
            return None
        actions = self._actions(state)
        terms = runner.terms_on(plan, versions, due)
        view = PlanNextView(
            due_date=due,
            trade_date=max(today, runner.ready_day(terms, due, actions)),
            skipped=plan.skip_date == due,
            currency=terms.currency,
            amount=terms.amount,
            carried=carried,
        )
        if not isinstance(terms.target, MixTarget):
            return view
        try:
            quotes = actions.prices(terms.tickers, today, terms.currency)
        except Exception as exc:  # the page still shows the date and the amount
            _log.warning("plans.preview.no_prices", plan_id=plan.id, error=type(exc).__name__)
            return view
        sizing = size_lines(
            terms.amount + carried,
            terms.target.weights,
            {t: q[0] for t, q in quotes.items()},
            held,
        )
        from stonks.execution.cost_estimate import OrderCostEstimator

        estimator = OrderCostEstimator.from_settings(self._ctx.settings)
        fees = 0.0
        lines: list[PlanBuyLineView] = []
        for line in sizing.lines:
            quote = quotes.get(line.ticker)
            if line.shares > 0:
                cost = estimator.estimate(
                    side="buy", quantity=line.shares, price=line.price, ticker=line.ticker
                )
                fees += cost.total if cost is not None else 0.0
            lines.append(
                PlanBuyLineView(
                    ticker=line.ticker,
                    currency=terms.currency,
                    trade_date=open_day(due, actions.calendar(line.ticker)),
                    shares=line.shares,
                    money=line.money,
                    price=line.price,
                    price_date=quote[1] if quote else None,
                    reason=REASONS.get(line.reason) if line.reason else None,
                    status="open" if line.shares > 0 else "skipped",
                )
            )
        share = fees / terms.amount if terms.amount else None
        return view.model_copy(
            update={
                "lines": lines,
                "estimated_fees": round(fees, 2),
                "fee_share": share,
                "fee_warning": share is not None and share > FEE_WARN_SHARE,
            }
        )
