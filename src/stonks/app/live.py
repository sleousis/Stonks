"""LiveService: the owner's settings of a live portfolio (roadmap 19.6, 19.7, 19.9).

- **Allocation**: how much Stonks may trade in the portfolio. Set by hand
  only. There are no automatic steps or suggestions, and a bad week never
  changes it.
- **Account profile**: where the broker account is held (US, EU or UK),
  cash or margin, retail or professional. It picks the account rules. It
  is locked while the portfolio trades real money (``live_small`` or up).
  A margin profile (roadmap 19.13) also needs margin accounts on
  (``[production.risk.rules.account_rules] margin_accounts``, off by
  default), the account rules and the margin call rule on, the risks
  acknowledged, and the broker itself reporting a margin account.
- **Margin** (19.13): buying power and margin use, read from the broker
  now, with the latest margin check and the pattern day trader state.
- **Stage** (19.9): ``sim_paper``, ``gateway_readonly``, ``broker_paper``, ``live_small``,
  ``live_scale``. An exchange with no test account has ``exchange_practice``
  in place of ``broker_paper``, where each order type also goes through the
  exchange's check-only mode (REQ-LEAD-COIN-18). A promotion goes one stage up with a passing gate report
  computed now, a typed confirmation and ``live.manage`` (a fresh second
  factor). A demotion goes down with a reason and ``portfolio.trade``.
- **Stops** (REQ-EXEC-DOWN-2, DOWN-3, DOWN-10): which real-money positions
  have no confirmed stop at the broker and why, whether the broker can hold
  one at all, and the owner's choice before real money: protective stops
  on, or the risk accepted in writing. At a broker that cannot hold a stop
  only the second is offered.
- **Preview** (19.9): a dry run of the live book through the broker's
  what-if. It never transmits, so it needs ``portfolio.trade`` only.
- **Path to real money** (REQ-UX-MONEY-13, REQ-EXEC-STAGE-12): every gate
  left between paper and live, in order, each with its state and the one
  action that clears it (``production/live/path.py``). Read only.

Reading needs ``data.read`` and the portfolio (another person's reads as
missing, admins included). Changing either needs ``live.manage``: a
trader with a fresh second factor in the web app (403
``step_up_required`` otherwise, and always for API tokens). Every change
writes an ``audit_log`` row.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from stonks.accounts import NotFound, effective_risk, owned_portfolio
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID, Portfolio
from stonks.accounts.rules import AccountProfile, registered_account_rules
from stonks.accounts.rules.day_trading import DayTradingRule, day_trading_rule, rule_confirmed
from stonks.accounts.rules.profiles import ProfileError, get_profile, set_profile
from stonks.app.actors import actor_names
from stonks.app.book_stamp import BookStamped
from stonks.app.context import AppContext
from stonks.app.errors import AppError, ConflictError, NotFoundError, ValidationError
from stonks.app.live_record import LiveRecordView
from stonks.app.manual_orders import BrokerClosedError, api_broker
from stonks.app.order_costs import taxed_costs
from stonks.app.portfolio import PortfolioView
from stonks.app.price_currency import Priced, price_views
from stonks.app.replay import KeptReplays
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.backtest.market_taxes import MarketTaxSettings
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.jurisdictions import Jurisdiction
from stonks.core.types import Portfolio as Book
from stonks.execution.brokers.base import AccountReader, LiveAccountState, StopSupport
from stonks.execution.brokers.practice import PracticeBroker
from stonks.logging import get_logger
from stonks.production.live.alerts import notify_stage_change
from stonks.production.live.allocation import AllocationError, get_allocation, set_allocation
from stonks.production.live.first_orders import first_orders_left
from stonks.production.live.gates import (
    GateCheck,
    GateFacts,
    GateReport,
    gate_days,
    gate_report,
    stage_since,
)
from stonks.production.live.order_checks import (
    OrderCheck,
    latest_order_checks,
    practised_ticker,
    run_order_checks,
)
from stonks.production.live.owner_steps import UnknownStepError, owner_steps, tick_step
from stonks.production.live.paper_limits import paper_algo_warnings
from stonks.production.live.path import PathPlace, PathState, RealMoneyPath, real_money_path
from stonks.production.live.path_dates import PathTimeline, StrategyPaper
from stonks.production.live.practice import BrokerRoute, portfolio_route
from stonks.production.live.preview import LivePreview, PreviewError, live_book, run_preview
from stonks.production.live.stages import (
    PRACTICE,
    LiveStage,
    StageError,
    change_stage,
    get_stage,
    next_stage,
    stage_history,
    stage_index,
    stage_path,
    trades_real_money,
)
from stonks.production.live.stamp import BookStamp, BookStamps
from stonks.production.live.stop_choice import (
    ACCEPT_PHRASE,
    ACCEPT_STATEMENT,
    accept_stop_risk,
    stop_risk_acceptance,
    stop_settings_for,
    turn_stops_on,
)
from stonks.production.live.stop_support import portfolio_stop_support, stop_note
from stonks.production.live.stops import SettingsFor
from stonks.production.live.unprotected import (
    Holder,
    StopGapReason,
    UnprotectedPosition,
    unprotected_positions,
)
from stonks.production.ownership import ledger_positions_at, managed_view, traded_tickers
from stonks.production.portfolio_broker import is_system_book
from stonks.production.rules import RiskAdjustment
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.app.upstream import UpstreamSession
    from stonks.production.tick import TraderFactory

_log = get_logger("stonks.app.live")


class LiveAllocationView(BaseModel):
    portfolio_id: str
    #: ``None``: never set, so nothing may open in the live book.
    amount: float | None
    currency: str | None
    reason: str | None
    updated_at: UtcDatetime | None
    updated_by: str | None


class LiveAllocationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: float = Field(ge=0, allow_inf_nan=False)
    currency: str = Field(min_length=3, max_length=3)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class _AccountProfileFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction: Jurisdiction
    account_type: Literal["cash", "margin"] = "cash"
    client_class: Literal["retail", "professional"] = "retail"
    base_currency: str = Field(default="USD", min_length=3, max_length=3)
    fx_policy: Literal["refuse", "convert"] = "refuse"
    wash_sale_mode: Literal["warn", "block"] = "warn"
    allow_short: bool = False
    #: The day trading rule the broker applies to this margin account: the
    #: old 25,000 USD count, the intraday margin standard that replaced it
    #: on 2026-06-04, or none. ``null``: not confirmed, so the old count
    #: holds.
    day_trading_rule: DayTradingRule | None = None
    #: The day the broker confirmed that rule.
    day_trading_confirmed_on: date | None = None

    @field_validator("base_currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class AccountProfileBody(_AccountProfileFields):
    #: A switch to a margin account needs this: margin lends you money, so
    #: losses can pass what you put in, and the broker may sell positions
    #: without asking when the account falls below its maintenance margin.
    acknowledge_margin_risks: bool = False


class AccountProfileView(_AccountProfileFields):
    portfolio_id: str


class MarginAccountView(BaseModel):
    """The account as the broker reports it now."""

    currency: str
    equity: float
    cash: float
    available_funds: float
    buying_power: float
    excess_liquidity: float | None
    initial_margin: float
    maintenance_margin: float
    #: Maintenance margin over equity (0 for a cash account).
    margin_use: float | None
    #: Excess liquidity over equity. At or below 0 the broker may sell.
    cushion: float | None
    #: ``ok``, ``warn``, ``reduce`` or ``call``. ``None`` for a cash account.
    level: Literal["ok", "warn", "reduce", "call"] | None
    #: Initial margin new orders may still use: the buffered share of
    #: equity minus the initial margin in use (margin accounts).
    margin_room: float | None
    account_type: Literal["cash", "margin"]
    #: What the broker itself says the account is (``None``: it did not say).
    reported_type: Literal["cash", "margin"] | None
    day_trades_remaining: int | None


class PdtView(BaseModel):
    #: The day trading rule that holds for the account today (``null``: a
    #: cash account or no profile).
    rule: DayTradingRule | None
    #: The broker confirmed that rule and the owner recorded it.
    confirmed: bool
    #: The old pattern day trader rule binds: a margin account under the threshold.
    applies: bool
    equity_threshold: float = Field(description="In US dollars: the rule is a US one.")
    max_day_trades: int
    window_days: int
    #: The broker's count (``None``: it sent none).
    day_trades_remaining: int | None


class MarginCheckView(BaseModel):
    checked_at: UtcDatetime
    source: Literal["tick", "monitor"]
    level: Literal["ok", "warn", "reduce", "call"]
    cushion: float | None
    currency: str | None = Field(
        default=None,
        description="The currency of the account at the broker. Null while it cannot be read.",
    )
    equity: float
    maintenance_margin: float


class MarginView(BaseModel):
    portfolio_id: str
    #: The saved profile's account type (``None``: no profile).
    profile_type: Literal["cash", "margin"] | None
    #: Whether margin accounts are on for this portfolio.
    margin_accounts_on: bool
    #: ``None`` when the portfolio has no broker or the read failed.
    account: MarginAccountView | None
    read_error: str | None
    #: Share of equity the what-if margin leaves unused.
    buffer: float
    warn_cushion: float
    reduce_cushion: float
    restore_cushion: float
    pdt: PdtView
    latest_check: MarginCheckView | None


class BrokerCapabilityView(BaseModel):
    """One broker capability the portfolio needs (REQ-EXEC-BRK-18)."""

    name: Literal["account", "what_if", "quotes", "stops", "borrow", "executions"]
    label: str
    needed_for: str
    #: What happens while the broker lacks it (opens fail closed).
    when_missing: str
    available: bool
    #: ``available`` or ``not available at this broker``.
    status: str


class BrokerCapabilitiesView(BaseModel):
    portfolio_id: str
    #: ``False`` for a paper portfolio: there is no broker to check.
    has_broker: bool
    #: Why the broker could not be opened, or ``None``.
    read_error: str | None
    capabilities: list[BrokerCapabilityView]


#: The live safeguards and protections, in the order the tick runs them.
LIVE_RULES: tuple[str, ...] = (
    "capital_ramp",
    "live_notional_caps",
    "live_share_caps",
    "price_band",
    "account_rules",
    "max_orders_per_run",
    "stop_cooldown",
    "stop_guard",
    "losing_lock",
    "protective_stops",
)
#: Live settings that are not risk rules, so the risk layer's own on and off
#: does not apply: ``protective_stops`` places stops and drops no order.
_NOT_RULES = frozenset({"protective_stops"})


class LiveRuleView(BaseModel):
    #: The risk rule's name (``capital_ramp``, ``price_band``, ...).
    name: str
    #: Whether the rule acts on this portfolio's live book.
    on: bool
    #: The rule's settings as this portfolio follows them.
    settings: dict[str, Any]
    #: Why it does not act although it is turned on: the broker's name and
    #: what it cannot do. ``None``: nothing stands in its way.
    blocked: str | None = None


class AccountRuleView(BaseModel):
    #: The account rule's name (``settled_cash``, ``pdt``, ...).
    name: str
    #: Whether it applies to the portfolio's account profile (``false``
    #: while no profile is set).
    applies: bool


class LiveRulesView(BaseModel):
    portfolio_id: str
    #: Every live safeguard and protection with its state.
    safeguards: list[LiveRuleView]
    #: Whether the account rules engine is on for this portfolio.
    account_rules_on: bool
    #: Whether the owner set an account profile. Without one, a live book
    #: with the account rules on opens nothing.
    profile_set: bool
    #: Every account rule and whether it applies to the profile.
    account_rules: list[AccountRuleView]


class GateDayView(BaseModel):
    session_date: date
    stage: LiveStage
    orders_sent: int
    orders_filled: int
    orders_rejected: int
    #: Orders our own rules dropped (not failures).
    orders_refused: int
    stuck_orders: int
    fills: int
    fills_missing_commission: int
    tca_orders: int
    #: Realised shortfall minus the cost model's estimate, in bps.
    tca_gap_bps: float | None
    live_return: float | None
    model_return: float | None
    #: ``None``: no reconcile report to read that session.
    drift_items: int | None
    reject_rate: float
    clean: bool


class PromotionPreviewView(BaseModel):
    """The order preview taken when a portfolio moved up a stage
    (REQ-EXEC-STAGE-9), kept with the gate report of that move."""

    #: ``False``: no preview could run, and ``reason`` says why. A preview
    #: never blocks a move up.
    available: bool
    reason: str | None = None
    taken_at: UtcDatetime
    preview: LivePreviewView | None = None


class StageChangeView(BaseModel):
    id: int
    from_stage: LiveStage
    to_stage: LiveStage
    direction: Literal["promote", "demote"]
    actor: str
    #: The person's name when the actor is one.
    actor_name: str | None = None
    reason: str
    #: The gate report the promotion passed (``None`` for a demotion).
    gate_report: dict[str, Any] | None
    #: The orders the live book would have sent at that moment (``None`` for
    #: a demotion and for moves made before previews were kept).
    preview: PromotionPreviewView | None = None
    created_at: UtcDatetime


class OrderCheckView(BaseModel):
    order_type: Literal["market", "limit"]
    ticker: str
    quantity: float
    #: Whether the exchange would take such an order.
    passed: bool
    detail: str
    checked_at: UtcDatetime


class OrderChecksView(BaseModel):
    """The exchange's check-only mode: it reads an order and places
    nothing (REQ-LEAD-COIN-18)."""

    broker: str
    #: The order types that have to pass. Empty: the exchange has no such mode.
    order_types: list[str]
    #: The newest answer per order type in this stay at the stage.
    checks: list[OrderCheckView]


class OrderChecksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The coin to check with. Left out: the last one traded in practice.
    ticker: str | None = Field(default=None, min_length=1, max_length=40)


class LiveStageView(BaseModel):
    portfolio_id: str
    stage: LiveStage
    #: The stages this portfolio walks, lowest first. An exchange with no
    #: test account has ``exchange_practice`` in place of ``broker_paper``.
    path: list[LiveStage]
    #: At the practice stage only.
    order_checks: OrderChecksView | None = None
    #: How many of the first real orders are still held to the exchange's
    #: smallest size. ``None``: this broker holds none.
    first_orders_left: int | None = None
    #: Where a promotion leads (``None`` at the top).
    next_stage: LiveStage | None
    #: Whether this stage trades real money.
    real_money: bool
    #: The newest changes first.
    history: list[StageChangeView]
    #: The last sessions' gate metrics, oldest first.
    days: list[GateDayView]
    #: Things to know at this stage, such as an algo IBKR paper does not
    #: run (REQ-EXEC-ALGO-9). Empty most of the time.
    warnings: list[str] = Field(default_factory=list)


class GateCheckView(BaseModel):
    name: str
    #: ``None``: the data does not exist yet. Shown, and not blocking.
    passed: bool | None
    detail: str
    value: Any = None
    required: Any = None


class GateReportView(BaseModel):
    portfolio_id: str
    from_stage: LiveStage
    #: The stage a promotion leads to (``None`` at the top).
    target: LiveStage | None
    passed: bool
    checks: list[GateCheckView]
    metrics: dict[str, Any]
    computed_at: UtcDatetime
    #: What the stage's broker does not model (IBKR paper's simulator,
    #: REQ-EXEC-STAGE-10): read the TCA gap there as plumbing only.
    notes: list[str] = Field(default_factory=list)


class PathItemView(BaseModel):
    key: str
    title: str
    #: ``waiting``: someone else acts (an admin). ``later``: behind an
    #: earlier stage.
    state: PathState
    detail: str
    #: The one action that clears it (``None`` once done).
    action: str | None
    #: Where the action lives in the console.
    place: PathPlace | None
    value: Any = None
    required: Any = None
    #: The earliest date this gate can pass, counted in sessions of the
    #: portfolio's exchange from today's progress (REQ-LEAD-START-1).
    due: date | None = None


class OwnerStepView(BaseModel):
    """A step Stonks cannot see, ticked by the portfolio's owner
    (REQ-LEAD-START-2)."""

    key: str
    title: str
    detail: str
    #: The guide, a path in this install's docs.
    guide: str
    done: bool
    #: When the latest tick or untick was given.
    at: UtcDatetime | None = None


class OwnerStepBody(BaseModel):
    done: bool


class RealMoneyPathView(BaseModel):
    """Every gate left between paper and live for one portfolio, in order."""

    portfolio_id: str
    stage: LiveStage
    #: The first item not done (``None``: the path is walked).
    next_key: str | None
    #: Every item is done: the portfolio trades real money.
    ready: bool
    items: list[PathItemView]
    #: The earliest date of the first real order (REQ-LEAD-START-1), and
    #: the sessions of the portfolio's exchange until then.
    first_real_order: date | None = None
    first_real_order_sessions: int | None = None
    #: The exchange calendar the dates are counted in.
    calendar: str | None = None
    #: The steps Stonks cannot see, with the owner's ticks.
    owner_steps: list[OwnerStepView] = Field(default_factory=list)


class UnprotectedPositionView(BaseModel):
    """One position, or a part of one, with no confirmed stop."""

    ticker: str
    #: ``strategy`` (Stonks bought it), ``by_hand`` (you did, here) or
    #: ``outside`` (the account holds it, Stonks never traded it).
    holder: Holder
    quantity: float = Field(description="The holder's whole position. A short is negative.")
    covered: float = Field(description="How much of it a confirmed stop covers.")
    share_of_portfolio: float | None = Field(
        description="The value with no stop over the portfolio's value (0.05 = 5%); null when "
        "there is no price or no exchange rate."
    )
    reason: StopGapReason
    detail: str | None = Field(description="The broker's words when it refused the stop.")
    since: UtcDatetime | None = Field(description="Since when it has no stop; null when unknown.")


class LiveStopsView(BookStamped):
    portfolio_id: str
    #: The portfolio trades real money now.
    real_money: bool
    #: Protective stops are turned on for the whole portfolio. They act only
    #: where ``broker_holds_stops`` is not false.
    stops_on: bool
    #: The broker this portfolio trades at. ``None``: none is linked.
    broker: str | None
    #: Whether a stop can wait at that broker while Stonks is off (eToro and
    #: Alpaca: no). ``None``: no broker is linked.
    broker_holds_stops: bool | None
    #: Why it cannot, in one plain sentence that names the broker.
    stop_note: str | None
    #: Your system or your own limits turn them on for every portfolio, so
    #: this one cannot be without.
    stops_required: bool
    #: When the owner accepted in writing that positions have no stop.
    accepted_at: UtcDatetime | None
    #: What the owner accepts, and the words to type under it.
    accept_statement: str = ACCEPT_STATEMENT
    accept_phrase: str = ACCEPT_PHRASE
    #: The real-money positions with no confirmed stop (empty on paper).
    unprotected: list[UnprotectedPositionView]


class StopChoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: ``stops_on`` turns protective stops on for this portfolio.
    #: ``accept_risk`` keeps them off and records that you accept it.
    choice: Literal["stops_on", "accept_risk"]
    #: For ``accept_risk``: type ``accept_phrase`` word for word.
    confirm: str = Field(default="", max_length=60)


class StagePromoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_stage: LiveStage
    reason: str = Field(min_length=1, max_length=500)
    #: Type the target stage's name again to confirm.
    confirm: str = Field(min_length=1, max_length=40)


class StageDemoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_stage: LiveStage
    reason: str = Field(min_length=1, max_length=500)


class WhatIfView(BaseModel):
    initial_margin_change: float
    maintenance_margin_change: float
    equity_with_loan_after: float
    commission: float | None
    commission_currency: str | None
    #: The broker refused the order in the what-if (its text).
    warning: str | None


class AdjustmentView(BaseModel):
    ticker: str
    side: str
    rule: str
    original_quantity: float
    adjusted_quantity: float
    reason: str


class PreviewOrderView(Priced):
    client_id: str
    ticker: str
    side: str
    quantity: float
    order_type: str
    limit_price: float | None
    time_in_force: str | None
    position_effect: str | None
    strategy_id: str | None
    notional: float | None
    what_if: WhatIfView | None
    #: Why the what-if failed. A failed what-if never lets a buy through.
    what_if_error: str | None
    adjustments: list[AdjustmentView]


class PreviewAccountView(BaseModel):
    equity: float
    cash: float
    settled_cash: float
    available_funds: float
    buying_power: float
    currency: str
    account_type: str


class LivePreviewView(BookStamped):
    portfolio_id: str
    as_of: date
    stage: LiveStage
    #: The live book's outcome in the dry run (``ok``, ``noop``, ...).
    status: str
    #: Why the book decided nothing, when it did.
    reason: str | None
    orders: list[PreviewOrderView]
    #: Every rule adjustment, dropped orders included.
    adjustments: list[AdjustmentView]
    #: The account as the broker reports it (``None``: not read).
    account: PreviewAccountView | None
    allocation: float | None
    what_if_available: bool
    #: Always false: a preview never sends an order.
    transmitted: bool
    notes: list[str]


#: Opens the broker of a live portfolio (``None``: it has none). Tests pass
#: their own. The broker is closed after each use.
BrokerOpener = Callable[[Portfolio], Any]


def _closed_why(exc: Exception) -> str:
    """Why the broker could not be opened, without the words around it."""
    return exc.reason if isinstance(exc, BrokerClosedError) else str(exc)


class LiveService:
    def __init__(self, context: AppContext, *, brokers: BrokerOpener | None = None) -> None:
        self._ctx = context
        self._brokers = brokers
        self._replays = KeptReplays()

    def get_allocation(self, principal: Principal, portfolio_id: str) -> LiveAllocationView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            self._owned(state, principal, portfolio_id)
            got = get_allocation(state, portfolio_id)
        if got is None:
            return LiveAllocationView(
                portfolio_id=portfolio_id,
                amount=None,
                currency=None,
                reason=None,
                updated_at=None,
                updated_by=None,
            )
        return LiveAllocationView(
            portfolio_id=portfolio_id,
            amount=got.amount,
            currency=got.currency,
            reason=got.reason,
            updated_at=datetime.fromisoformat(got.updated_at),
            updated_by=got.updated_by,
        )

    def set_allocation(
        self, principal: Principal, portfolio_id: str, body: LiveAllocationUpdate
    ) -> LiveAllocationView:
        require(principal, Permission.LIVE_MANAGE)
        with self._ctx.state() as state:
            self._owned(state, principal, portfolio_id)
            try:
                set_allocation(
                    state,
                    portfolio_id,
                    body.amount,
                    currency=body.currency,
                    actor=principal.actor,
                    reason=body.reason,
                )
            except AllocationError as exc:
                raise ValidationError(str(exc)) from exc
        return self.get_allocation(principal, portfolio_id)

    def get_profile(self, principal: Principal, portfolio_id: str) -> AccountProfileView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            self._owned(state, principal, portfolio_id)
            got = get_profile(state, portfolio_id)
        if got is None:
            raise NotFoundError(f"portfolio {portfolio_id!r} has no account profile")
        return _profile_view(got)

    def set_profile(
        self, principal: Principal, portfolio_id: str, body: AccountProfileBody
    ) -> AccountProfileView:
        require(principal, Permission.LIVE_MANAGE)
        fields = body.model_dump(exclude={"acknowledge_margin_risks", "day_trading_confirmed_on"})
        on = body.day_trading_confirmed_on
        profile = AccountProfile(
            portfolio_id=portfolio_id,
            day_trading_confirmed_on=None if on is None else on.isoformat(),
            **fields,
        )
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            stage = get_stage(state, portfolio_id)
            if trades_real_money(stage):
                raise ConflictError(
                    "the account profile is locked while the portfolio trades real money"
                    f" ({stage}): move it down to a stage without real money to change it"
                )
            details: dict[str, Any] = {}
            if profile.account_type == "margin":
                old = get_profile(state, portfolio_id)
                switching = old is None or old.account_type != "margin"
                details = self._check_margin_choice(state, portfolio, body, switching)
            try:
                saved = set_profile(state, profile, actor=principal.actor, details=details)
            except ProfileError as exc:
                raise ValidationError(str(exc)) from exc
        return _profile_view(saved)

    def _check_margin_choice(
        self,
        state: SqliteState,
        portfolio: Portfolio,
        body: AccountProfileBody,
        switching: bool,
    ) -> dict[str, Any]:
        """Refuse a margin profile unless margin accounts are on, its guards
        are on, the risks are acknowledged and the broker reports a margin
        account (roadmap 19.13). The audit details on success."""
        rules = self._policy(state, portfolio).rules
        if not rules.account_rules.margin_accounts:
            raise ConflictError(
                "margin accounts are off: the admin turns them on with"
                " [production.risk.rules.account_rules] margin_accounts = true"
            )
        missing = [
            name
            for name, on in (
                ("account_rules", rules.account_rules.enabled),
                ("margin_call", rules.margin_call.enabled),
            )
            if not on
        ]
        if missing:
            raise ConflictError(
                "a margin account needs these risk rules on first: " + ", ".join(missing)
            )
        if switching and not body.acknowledge_margin_risks:
            raise ValidationError(
                "a margin account needs the risks acknowledged (acknowledge_margin_risks)"
            )
        account, error = self._read_account(portfolio)
        if account is None:
            raise ConflictError(f"could not read the broker account to check its type: {error}")
        if account.account_type != "margin":
            raise ConflictError(
                "the broker link is set up as a cash account"
                " ([brokers.ibkr.gateways.<name>] account_type)"
            )
        if account.reported_type != "margin":
            said = (
                f"reports {account.reported_type}"
                if account.reported_type
                else "does not report its type"
            )
            raise ConflictError(f"the broker {said}: a margin profile needs a margin account")
        return {"broker_reported_type": account.reported_type, "risks_acknowledged": True}

    def _policy(self, state: SqliteState, portfolio: Portfolio) -> Any:
        """The policy the portfolio's book follows: the system's, tightened
        by the owner's limits and the portfolio's own."""
        return effective_risk(state, portfolio.id, self._ctx.settings.production.risk)

    def _read_account(self, portfolio: Portfolio) -> tuple[LiveAccountState | None, str | None]:
        """The broker's account now, or ``(None, why)``. The broker is
        closed after the read."""
        try:
            broker = (
                self._brokers(portfolio)
                if self._brokers is not None
                else api_broker(self._ctx, portfolio)
            )
        except Exception as exc:
            return None, _closed_why(exc)
        if broker is None:
            return None, "the portfolio has no broker"
        try:
            if not isinstance(broker, AccountReader):
                return None, "the broker does not report its account"
            return broker.fetch_account(), None
        except Exception as exc:
            return None, str(exc)
        finally:
            close = getattr(broker, "close", None)
            if callable(close):
                with contextlib.suppress(Exception):  # a close that fails is ignored
                    close()

    def capabilities(self, principal: Principal, portfolio_id: str) -> BrokerCapabilitiesView:
        """What the portfolio needs from its broker (by its account
        profile) and whether the broker has each, checked on the broker now
        (REQ-EXEC-BRK-18). Read only. The broker is closed after."""
        from stonks.execution.brokers.capability_report import (
            capability_report,
            needed_capabilities,
        )

        require(principal, Permission.READ)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            profile = get_profile(state, portfolio_id)
        needs = needed_capabilities(
            margin=profile is not None and profile.account_type == "margin",
            allow_short=profile is not None and profile.allow_short,
        )
        try:
            broker = (
                self._brokers(portfolio)
                if self._brokers is not None
                else api_broker(self._ctx, portfolio)
            )
        except Exception as exc:
            return BrokerCapabilitiesView(
                portfolio_id=portfolio_id,
                has_broker=True,
                read_error=_closed_why(exc),
                capabilities=[],
            )
        if broker is None:
            return BrokerCapabilitiesView(
                portfolio_id=portfolio_id, has_broker=False, read_error=None, capabilities=[]
            )
        try:
            report = capability_report(broker, needs)
        finally:
            close = getattr(broker, "close", None)
            if callable(close):
                with contextlib.suppress(Exception):  # a close that fails is ignored
                    close()
        return BrokerCapabilitiesView(
            portfolio_id=portfolio_id,
            has_broker=True,
            read_error=None,
            capabilities=[
                BrokerCapabilityView(
                    name=c.name,
                    label=c.label,
                    needed_for=c.needed_for,
                    when_missing=c.when_missing,
                    available=c.available,
                    status=c.status,
                )
                for c in report
            ],
        )

    def margin(self, principal: Principal, portfolio_id: str) -> MarginView:
        """Buying power and margin use, read from the broker now (roadmap
        19.13), with the margin settings, the pattern day trader state and
        the latest margin check. Read only."""
        from stonks.production.live.margin import latest_check, margin_level

        require(principal, Permission.READ)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            profile = get_profile(state, portfolio_id)
            rules = self._policy(state, portfolio).rules
            last = latest_check(state, portfolio_id)
        account, error = self._read_account(portfolio)
        accounts = rules.account_rules
        call = rules.margin_call
        view: MarginAccountView | None = None
        if account is not None:
            margin = account.account_type == "margin"
            room = (1.0 - accounts.margin_buffer) * account.equity - account.initial_margin
            view = MarginAccountView(
                currency=account.currency,
                equity=account.equity,
                cash=account.cash,
                available_funds=account.available_funds,
                buying_power=account.buying_power,
                excess_liquidity=account.excess_liquidity,
                initial_margin=account.initial_margin,
                maintenance_margin=account.maintenance_margin,
                margin_use=account.maintenance_margin / account.equity
                if account.equity > 0
                else None,
                cushion=account.cushion if margin else None,
                level=margin_level(account, call) if margin else None,
                margin_room=max(room, 0.0) if margin else None,
                account_type=account.account_type,
                reported_type=account.reported_type,
                day_trades_remaining=account.day_trades_remaining,
            )
        rule = day_trading_rule(profile, SYSTEM_CLOCK.now().date())
        return MarginView(
            portfolio_id=portfolio_id,
            profile_type=None if profile is None else profile.account_type,
            margin_accounts_on=bool(accounts.margin_accounts),
            account=view,
            read_error=error,
            buffer=accounts.margin_buffer,
            warn_cushion=call.warn_cushion,
            reduce_cushion=call.reduce_cushion,
            restore_cushion=call.restore_cushion,
            pdt=PdtView(
                rule=rule,
                confirmed=rule is not None and rule_confirmed(profile),
                applies=rule == "pattern_day_trader"
                and (account is None or account.equity < accounts.pdt_equity_threshold),
                equity_threshold=accounts.pdt_equity_threshold,
                max_day_trades=accounts.pdt_max_day_trades,
                window_days=accounts.pdt_window_days,
                day_trades_remaining=None if account is None else account.day_trades_remaining,
            ),
            latest_check=None
            if last is None
            else MarginCheckView(
                checked_at=datetime.fromisoformat(last.checked_at),
                source=last.source,
                level=last.level,
                cushion=last.cushion,
                currency=None if account is None else account.currency,
                equity=last.equity,
                maintenance_margin=last.maintenance_margin,
            ),
        )

    def rules(self, principal: Principal, portfolio_id: str) -> LiveRulesView:
        """Which live safeguards and account rules act on this portfolio,
        read from the policy its book follows (the system policy tightened
        by the owner's limits and the portfolio's own). Read only."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            profile = get_profile(state, portfolio_id)
            policy = self._policy(state, portfolio)
            #: What the broker cannot do, per safeguard that needs it.
            cannot = {"protective_stops": stop_note(state, self._ctx.settings, portfolio_id)}
        safeguards: list[LiveRuleView] = []
        for name in LIVE_RULES:
            rule = getattr(policy.rules, name)
            asked = bool((policy.enabled or name in _NOT_RULES) and rule.active)
            blocked = cannot.get(name) if asked else None
            safeguards.append(
                LiveRuleView(
                    name=name,
                    on=asked and blocked is None,
                    settings=rule.model_dump(mode="json"),
                    blocked=blocked,
                )
            )
        applying = (
            {r.name for r in registered_account_rules(profile)} if profile is not None else set()
        )
        return LiveRulesView(
            portfolio_id=portfolio_id,
            safeguards=safeguards,
            account_rules_on=next(r.on for r in safeguards if r.name == "account_rules"),
            profile_set=profile is not None,
            account_rules=[
                AccountRuleView(name=r.name, applies=r.name in applying)
                for r in registered_account_rules()
            ],
        )

    # ---- protective stops before and at real money (EXEC12) ------------------------

    def stops(self, principal: Principal, portfolio_id: str) -> LiveStopsView:
        """The stop choice and every real-money position with no confirmed
        stop, from the ledger and the latest snapshot. Read only: the broker
        is not asked."""
        from stonks.production.live.real_money import portfolio_trades_real_money

        require(principal, Permission.READ)
        settings = self._ctx.settings
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            settings_for = stop_settings_for(state, settings.production.risk, portfolio.id)
            accepted = stop_risk_acceptance(state, portfolio.id)
            support = portfolio_stop_support(state, settings, portfolio.id)
            real_money = portfolio_trades_real_money(state, settings, portfolio.id)
            required = self._stops_required(state, portfolio)
            stamp = BookStamps(state, settings).get(portfolio.id)
        on = settings_for(None).enabled
        held = support is None or support.holds
        return LiveStopsView(
            **stamp.fields(),
            portfolio_id=portfolio.id,
            real_money=real_money,
            stops_on=on,
            broker=None if support is None else support.broker,
            broker_holds_stops=None if support is None else support.holds,
            stop_note=None if support is None else support.sentence,
            stops_required=required,
            accepted_at=None
            if (on and held) or accepted is None
            else datetime.fromisoformat(accepted.accepted_at),
            unprotected=self._unprotected(portfolio.id, settings_for, support)
            if real_money
            else [],
        )

    def _unprotected(
        self, portfolio_id: str, settings_for: SettingsFor, support: StopSupport | None
    ) -> list[UnprotectedPositionView]:
        from stonks.app.portfolio import PortfolioService
        from stonks.production.corporate_actions import load_corporate_actions
        from stonks.production.live.checks import without_siblings

        book = PortfolioService(self._ctx).current(portfolio_id)
        snapshot = {p.ticker: p.quantity for p in book.positions}
        # another portfolio on the same account is Stonks' too
        siblings = {
            pid
            for gw in self._ctx.settings.brokers.ibkr.gateways.values()
            if portfolio_id in gw.portfolios
            for pid in gw.portfolios
        } - {portfolio_id}
        with self._ctx.state() as state, self._ctx.lake() as lake:
            actions = load_corporate_actions(lake, traded_tickers(state, {portfolio_id, *siblings}))
            outside: dict[str, float] = {}
            if book.taken_at is not None:
                ours = ledger_positions_at(state, portfolio_id, book.taken_at, actions)
                held = without_siblings(
                    state, snapshot, sorted(siblings), actions, on=book.taken_at.date()
                )
                _, outside = managed_view(Book(cash=0.0, positions=dict(held)), ours)
            found = unprotected_positions(
                state,
                portfolio_id,
                settings_for=settings_for,
                on=datetime.now(UTC).date(),
                outside=outside,
                actions=actions,
                support=support,
            )
        return _unprotected_views(found, self._share_per_unit(book, found))

    def _share_per_unit(
        self, book: PortfolioView, found: list[UnprotectedPosition]
    ) -> dict[str, float]:
        """The share of the portfolio's value one unit of each ticker is, in
        its base currency. A position opened since the latest snapshot is
        priced at its latest close only when the book holds one currency."""
        from stonks.app.portfolio import PortfolioService

        total = book.total_value_base
        if not total or total <= 0:
            return {}
        out = {
            p.ticker: abs(p.market_value_base / p.quantity) / total
            for p in book.positions
            if p.market_value_base is not None and p.quantity
        }
        missing = sorted({u.ticker for u in found} - set(out))
        if missing:
            service = PortfolioService(self._ctx)
            currencies = service.ticker_currencies(missing)
            closes = service.latest_closes(missing)
            out |= {
                t: abs(closes[t][0]) / total
                for t in missing
                if t in closes and currencies.get(t, book.base_currency) == book.base_currency
            }
        return out

    def _stops_required(self, state: SqliteState, portfolio: Portfolio) -> bool:
        """The system or the owner's own limits turn stops on everywhere."""
        policy = effective_risk(
            state, portfolio.id, self._ctx.settings.production.risk, own_limits=False
        )
        return bool(policy.rules.protective_stops.enabled)

    def choose_stops(
        self, principal: Principal, portfolio_id: str, body: StopChoiceBody
    ) -> LiveStopsView:
        """Protective stops on, or the risk accepted in writing (owner
        decision EXEC12). The owner's own step, with a fresh second factor.
        Both are audited. At a broker that cannot hold a stop, turning them
        on is refused with the reason, and the risk can be accepted even
        where the limits ask for stops everywhere (REQ-EXEC-DOWN-10)."""
        require(principal, Permission.LIVE_MANAGE)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            if portfolio.owner_id != principal.user_id:
                raise ConflictError("only the portfolio's owner chooses this")
            cannot = stop_note(state, self._ctx.settings, portfolio.id)
            if body.choice == "stops_on":
                if cannot is not None:
                    raise ConflictError(cannot)
                turn_stops_on(state, principal.scope, portfolio.id)
            else:
                if cannot is None and self._stops_required(state, portfolio):
                    raise ConflictError(
                        "protective stops are on for every portfolio here, so there is no risk"
                        " to accept"
                    )
                if body.confirm.strip() != ACCEPT_PHRASE:
                    raise ValidationError(f"type {ACCEPT_PHRASE} to accept")
                accept_stop_risk(state, principal.scope, portfolio.id)
        return self.stops(principal, portfolio_id)

    # ---- stages, gates and the preview (19.9) -------------------------------------

    def stage(self, principal: Principal, portfolio_id: str, days: int = 30) -> LiveStageView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            return self._stage_view(state, portfolio, days)

    def gate_report(self, principal: Principal, portfolio_id: str) -> GateReportView:
        """What a promotion to the next stage needs, checked now."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            report = self._report(state, portfolio)
        return GateReportView.model_validate(report.as_dict())

    def path(self, principal: Principal, portfolio_id: str) -> RealMoneyPathView:
        """Every gate left between paper and live, checked now."""
        from stonks.accounts.real_money import real_money_blockers

        require(principal, Permission.READ)
        settings = self._ctx.settings
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            facts = self._facts(state, portfolio)
            report = gate_report(
                state, portfolio.id, facts=facts, settings=settings.production.live.stages
            )
            blockers = real_money_blockers(
                state, portfolio.owner_id, settings.accounts.signup.versions
            )
            calendar = settings.production.live.submit.calendar
            path = real_money_path(
                state,
                portfolio.id,
                report=report,
                facts=facts,
                account_blockers=blockers,
                settings=settings.production.live.stages,
                today=date.fromisoformat(report.computed_at[:10]),
                timeline=self._timeline(state, portfolio.id, calendar),
                owner_steps=owner_steps(state, portfolio.id),
            )
        return _path_view(path, calendar)

    def tick_owner_step(
        self, principal: Principal, portfolio_id: str, step: str, body: OwnerStepBody
    ) -> RealMoneyPathView:
        """The owner ticks (or unticks) a step Stonks cannot see. Only the
        portfolio's owner: it is their own word (S10)."""
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            if portfolio.owner_id != principal.user_id:
                raise ConflictError("only the portfolio's owner ticks its steps")
            try:
                tick_step(state, portfolio.id, step, done=body.done, actor=principal.actor)
            except UnknownStepError as exc:
                raise NotFoundError(f"no step {step!r} on the path") from exc
        return self.path(principal, portfolio_id)

    def _timeline(
        self, state: SqliteState, portfolio_id: str, calendar: str
    ) -> PathTimeline | None:
        """The approval check's paper count per followed strategy, and the
        exchange calendar, for the dates of the path. ``None`` (no dates)
        when the calendar cannot be read."""
        from stonks.app.replay import book_strategies
        from stonks.production.golive import load_paper_period, required_paper_days
        from stonks.scheduling.calendar import get_calendar

        try:
            cal = get_calendar(calendar)
        except Exception as exc:
            _log.warning("live.path_calendar_unreadable", calendar=calendar, error=str(exc))
            return None
        registry = self._ctx.registry_on(state)
        policy = self._ctx.settings.golive
        papers: list[StrategyPaper] = []
        for sid in book_strategies(state, portfolio_id):
            try:
                period = load_paper_period(state, registry, sid)
            except KeyError:
                continue
            papers.append(
                StrategyPaper(
                    strategy_id=sid,
                    days=period.days,
                    need=required_paper_days(period.reports, policy),
                    active=period.status == "active",
                )
            )
        return PathTimeline(strategies=tuple(papers), calendar=cal)

    def promote(
        self, principal: Principal, portfolio_id: str, body: StagePromoteBody
    ) -> LiveStageView:
        """One stage up. The gate report is computed now and must pass."""
        require(principal, Permission.LIVE_MANAGE)
        return self._promote(principal, principal.actor, portfolio_id, body)

    def promote_from_shell(
        self, principal: Principal, portfolio_id: str, body: StagePromoteBody, *, actor: str
    ) -> LiveStageView:
        """``stonks live stage promote``: the operator's shell, trusted like
        ``stonks users``. The typed confirmation stands in for the second
        factor. The gate report must still pass."""
        require(principal, Permission.PORTFOLIO_TRADE)
        return self._promote(principal, actor, portfolio_id, body)

    def _promote(
        self, principal: Principal, actor: str, portfolio_id: str, body: StagePromoteBody
    ) -> LiveStageView:
        if body.confirm.strip() != body.to_stage:
            raise ValidationError(f"type {body.to_stage} to confirm moving up")
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            # what decides is checked now, never taken from a page's reading
            report = self._report(state, portfolio, fresh=True)
            if report.target != body.to_stage:
                raise ConflictError(
                    f"the portfolio is in {report.from_stage}: moving up leads to"
                    f" {report.target or 'nothing (the top stage)'}"
                )
            if not report.passed:
                failed = ", ".join(c.name for c in report.checks if c.passed is False)
                raise ConflictError(f"the gate to {body.to_stage} did not pass: {failed}")
            if trades_real_money(body.to_stage):
                # REQ-ACCT-REG-5, REQ-ACCT-REG-20: the owner's account checks
                # come before any real-money stage.
                from stonks.accounts.real_money import require_real_money

                require_real_money(
                    state, portfolio.owner_id, self._ctx.settings.accounts.signup.versions
                )
            kept = self._promotion_preview(principal, portfolio_id)
            try:
                change = change_stage(
                    state,
                    portfolio_id,
                    body.to_stage,
                    actor=actor,
                    reason=body.reason,
                    gate_report={**report.as_dict(), "preview": kept.model_dump(mode="json")},
                    test_account=portfolio_route(
                        state, self._ctx.settings, portfolio.id
                    ).test_account,
                )
            except StageError as exc:
                raise ConflictError(str(exc)) from exc
            if body.to_stage == "live_small":
                self._freeze_expectation(state, portfolio, change.id)
            notify_stage_change(state, change)
            return self._stage_view(state, portfolio, 30)

    def record(self, principal: Principal, portfolio_id: str) -> LiveRecordView:
        """The portfolio's real-money record: three returns per session,
        the test's range, one phrase, proof so far, the frozen expectation
        and the events (docs/requirements/lead.md, Gap 1)."""
        from stonks.app.live_record import build_record_view

        require(principal, Permission.READ)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            return build_record_view(
                state, portfolio.id, min_sessions=self._ctx.settings.golive.min_days
            )

    def _freeze_expectation(self, state: SqliteState, portfolio: Portfolio, change_id: int) -> None:
        """REQ-LEAD-GAP-5: what the tests expect, stored for good with the
        move to ``live_small``. A figure it cannot read is stored as
        missing, and the move goes ahead."""
        from stonks.production.live.expectation import (
            ExpectedStrategy,
            build_expectation,
            freeze_expectation,
        )
        from stonks.registry.versions import ModelVersionRegistry

        registry = self._ctx.registry_on(state)
        handles = {h.id: h for h in registry.list_all()}
        versions = ModelVersionRegistry.on(registry)
        subs = state.sql(
            "SELECT strategy_id, weight, mode FROM subscriptions WHERE portfolio_id = ?"
            " AND enabled = 1 AND mode IN ('paper', 'approve', 'auto') ORDER BY strategy_id",
            [portfolio.id],
        )
        followed = []
        for sub in subs:
            sid = sub["strategy_id"]
            handle = handles.get(sid)
            try:
                live_version: int | None = versions.live(sid).version
            except (StopIteration, KeyError):
                live_version = None
            followed.append(
                (
                    ExpectedStrategy(
                        strategy_id=sid,
                        weight=float(sub["weight"]),
                        mode=sub["mode"],
                        version=live_version,
                        params=dict(handle.params) if handle else {},
                    ),
                    registry.get_reports(sid) if handle else [],
                )
            )
        allocation = get_allocation(state, portfolio.id)
        expectation = build_expectation(
            portfolio.id,
            datetime.now(UTC).date(),
            followed,
            {
                "allocation": None
                if allocation is None
                else {"amount": allocation.amount, "currency": allocation.currency},
                "limits": dict(portfolio.risk_policy),
                "stages": self._ctx.settings.production.live.stages.model_dump(mode="json"),
            },
        )
        freeze_expectation(state, expectation, stage_change_id=change_id)

    def _promotion_preview(self, principal: Principal, portfolio_id: str) -> PromotionPreviewView:
        """The live book's next orders at the moment of a promotion
        (REQ-EXEC-STAGE-9). The checks decide the move: a preview that
        cannot run is kept as its reason and blocks nothing."""
        taken_at = datetime.now(UTC)
        try:
            view = self.preview(principal, portfolio_id)
        except ValidationError as exc:  # no live book yet, say
            return PromotionPreviewView(available=False, reason=str(exc), taken_at=taken_at)
        except Exception as exc:
            _log.warning(
                "live.promotion_preview_failed",
                portfolio_id=portfolio_id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            return PromotionPreviewView(
                available=False, reason="the order preview could not run", taken_at=taken_at
            )
        return PromotionPreviewView(available=True, taken_at=taken_at, preview=view)

    def demote(
        self,
        principal: Principal,
        portfolio_id: str,
        body: StageDemoteBody,
        *,
        actor: str | None = None,
    ) -> LiveStageView:
        """Down any number of stages. It only reduces risk, so it needs no
        second factor and no report. ``actor``: the shell's own name."""
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            route = portfolio_route(state, self._ctx.settings, portfolio.id)
            current = get_stage(state, portfolio_id)
            if stage_index(body.to_stage) >= stage_index(current):
                raise ConflictError(f"the portfolio is in {current}: demote to a lower stage")
            try:
                change = change_stage(
                    state,
                    portfolio_id,
                    body.to_stage,
                    actor=actor or principal.actor,
                    reason=body.reason,
                    test_account=route.test_account,
                )
            except StageError as exc:
                raise ConflictError(str(exc)) from exc
            notify_stage_change(state, change)
            return self._stage_view(state, portfolio, 30)

    def preview(self, principal: Principal, portfolio_id: str) -> LivePreviewView:
        """The live book's decision as a dry run, through the broker's
        what-if. Nothing is sent and nothing is booked."""
        from stonks.app.ticks import TickRequest, request_universe
        from stonks.production.settings_builder import build_tick_runtime
        from stonks.production.tick import TickPlan, load_tick_plan

        require(principal, Permission.PORTFOLIO_TRADE)
        settings = self._ctx.settings
        with self._ctx.state() as state, self._ctx.lake() as lake:
            portfolio = self._portfolio(state, principal, portfolio_id)
            # the books first (they do not depend on the universe), so a
            # portfolio with no live book is told so before any scoring
            books = build_tick_runtime(settings, [])
            if books.books_from_subscriptions:
                plan = load_tick_plan(state, books.settings, dry_run=True)
            elif portfolio_id == DEFAULT_PORTFOLIO_ID:
                plan = TickPlan.default(books.settings)
            else:
                raise ValidationError("a preview needs [production] books_from_subscriptions")
            try:
                live_book(plan, portfolio_id)
            except PreviewError as exc:
                raise ValidationError(str(exc)) from exc
            universe = request_universe(settings, lake, TickRequest(dry_run=True))
            runtime = build_tick_runtime(settings, universe)
            provider = _provider(state, portfolio, settings.brokers.kind)
            try:
                with _broker_session(self._ctx, provider) as (session, traders):
                    result = run_preview(
                        state,
                        lake,
                        self._ctx.registry_on(state),
                        runtime.settings,
                        replace(plan, traders=traders) if books.books_from_subscriptions else plan,
                        portfolio_id,
                        broker_factory=runtime.broker_factory,
                        deadline=session,
                    )
            except PreviewError as exc:
                raise ValidationError(str(exc)) from exc
            stamp = BookStamps(state, self._ctx.settings).get(portfolio_id)
        view = _preview_view(result, stamp)
        price_views(self._ctx, view.orders, portfolio_id=portfolio_id)
        return view

    def check_orders(
        self,
        principal: Principal,
        portfolio_id: str,
        body: OrderChecksBody,
        *,
        actor: str | None = None,
    ) -> LiveStageView:
        """Send one smallest buy of each order type to the exchange in its
        check-only mode (REQ-LEAD-COIN-18). Nothing trades. Only at the
        practice stage."""
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            portfolio = self._portfolio(state, principal, portfolio_id)
            route = portfolio_route(state, self._ctx.settings, portfolio.id)
            if get_stage(state, portfolio_id) != PRACTICE:
                raise ConflictError("order types are checked at the practice stage")
            if not route.checked_orders:
                raise ConflictError(f"{route.name} has no check-only mode")
            ticker = (body.ticker or practised_ticker(state, portfolio_id) or "").strip().upper()
            if not ticker:
                raise ValidationError(
                    "nothing was practised yet: let the portfolio trade in practice first,"
                    " or name a coin to check with"
                )
        broker: Any = None
        try:
            broker = (
                self._brokers(portfolio)
                if self._brokers is not None
                else api_broker(self._ctx, portfolio)
            )
            if not isinstance(broker, PracticeBroker):
                raise ConflictError("the portfolio does not practise at an exchange")
            with self._ctx.state() as state:
                run_order_checks(
                    state,
                    portfolio_id,
                    broker.venue,
                    ticker,
                    route.checked_orders,
                    by=actor or principal.actor,
                )
        except AppError:
            raise
        except Exception as exc:
            raise ConflictError(f"the check could not run: {exc}") from exc
        finally:
            close = getattr(broker, "close", None)
            if callable(close):
                with contextlib.suppress(Exception):  # a close that fails is ignored
                    close()
        return self.stage(principal, portfolio_id)

    def _stage_view(self, state: SqliteState, portfolio: Portfolio, days: int) -> LiveStageView:
        route = portfolio_route(state, self._ctx.settings, portfolio.id)
        return _stage_view(state, portfolio.id, days, route)

    def _report(
        self, state: SqliteState, portfolio: Portfolio, *, fresh: bool = False
    ) -> GateReport:
        return gate_report(
            state,
            portfolio.id,
            facts=self._facts(state, portfolio, fresh=fresh),
            settings=self._ctx.settings.production.live.stages,
        )

    def _facts(self, state: SqliteState, portfolio: Portfolio, *, fresh: bool = False) -> GateFacts:
        settings = self._ctx.settings
        return GateFacts(
            broker_linked=portfolio.kind == "broker" or is_system_book(settings, portfolio.id),
            allocation_set=get_allocation(state, portfolio.id) is not None,
            profile_set=get_profile(state, portfolio.id) is not None,
            stops_on=stop_settings_for(state, settings.production.risk, portfolio.id)(None).enabled,
            stop_support=portfolio_stop_support(state, settings, portfolio.id),
            route=portfolio_route(state, settings, portfolio.id),
            extra_checks=(
                self._replay(state, portfolio.id, fresh=fresh),
                *self._buyable(state, portfolio),
                *self._intraday(state, portfolio.id),
            ),
            market_taxes=self._market_taxes(state, portfolio.id),
        )

    def _intraday(self, state: SqliteState, portfolio_id: str) -> tuple[GateCheck, ...]:
        """REQ-LEAD-INTRA-4: what an intraday portfolio shows on paper
        before it trades real money."""
        from stonks.production.live.intraday_gate import intraday_checks
        from stonks.production.live.stages import REAL_MONEY

        target = next_stage(get_stage(state, portfolio_id))
        books = {b.portfolio_id for b in self._ctx.settings.engine.books}
        if portfolio_id not in books or target not in REAL_MONEY:
            return ()
        return tuple(intraday_checks(state, portfolio_id))

    def _market_taxes(self, state: SqliteState, portfolio_id: str) -> MarketTaxSettings:
        """The taxes on what the portfolio traded. Only the gate to real money
        prices its orders, so nothing is read before it."""
        costs = self._ctx.settings.backtest.costs
        if next_stage(get_stage(state, portfolio_id)) != "live_small":
            return costs.market_taxes
        rows = state.sql("SELECT DISTINCT ticker FROM fills WHERE portfolio_id = ?", [portfolio_id])
        traded = [str(r["ticker"]) for r in rows]
        return taxed_costs(self._ctx, costs, traded, SYSTEM_CLOCK.now().date()).market_taxes

    def _buyable(self, state: SqliteState, portfolio: Portfolio) -> tuple[GateCheck, ...]:
        """REQ-LEAD-START-3: on the way into broker paper or practice, every instrument
        a followed strategy can choose must be one the account may buy."""
        if get_stage(state, portfolio.id) != "gateway_readonly":
            return ()
        try:
            return (self._buyable_check(state, portfolio),)
        except Exception as exc:  # shown, never hidden
            _log.warning("live.buyable_check_failed", portfolio_id=portfolio.id, error=str(exc))
            return (GateCheck("instruments_buyable", False, f"the check could not run: {exc}"),)

    def _buyable_check(self, state: SqliteState, portfolio: Portfolio) -> GateCheck:
        from stonks.accounts.rules import AccountRuleInputs
        from stonks.accounts.rules.buyable import strategy_choices, unbuyable
        from stonks.accounts.rules.inputs import kid_flags, restricted_tickers
        from stonks.app.replay import book_strategies
        from stonks.plans.books import mix_tickers
        from stonks.production.live.context import instrument_facts
        from stonks.production.live.gates import buyable_check
        from stonks.production.own_lists import own_lists
        from stonks.production.universe import EmptyUniverseError, production_tickers

        profile = get_profile(state, portfolio.id)
        if profile is None:
            return buyable_check(None)
        settings = self._ctx.settings
        today = datetime.now(UTC).date()
        registry = self._ctx.registry_on(state)
        handles = {h.id: h for h in registry.list_all()}
        with self._ctx.lake() as lake:
            try:
                universe = production_tickers(lake, settings.production.universe, today)
            except EmptyUniverseError:
                universe = []
            lists = own_lists(registry, lake, today)
            choices = {
                sid: list(lists[sid].names)
                if sid in lists
                else strategy_choices(handles[sid].params, universe)
                for sid in book_strategies(state, portfolio.id)
                if sid in handles
            }
            if tickers := mix_tickers(state, portfolio.id):  # REQ-LEAD-COST-5
                choices["the plan"] = tickers
            facts = instrument_facts(lake, sorted({t for c in choices.values() for t in c}))
        inputs = AccountRuleInputs(
            profile=profile,
            as_of=today,
            instruments=facts,
            restricted=restricted_tickers(state, portfolio.id),
            kid_available=kid_flags(state, profile.jurisdiction),
        )
        return buyable_check({sid: unbuyable(inputs, tickers) for sid, tickers in choices.items()})

    def _replay(self, state: SqliteState, portfolio_id: str, *, fresh: bool) -> GateCheck:
        """Roadmap 23.15: the book's strategies replayed over the last
        sessions. Blocks on no decision or all errors, never on P&L. A
        fixed mix plan has no strategy whose decisions could be replayed.
        ``fresh``: replay now, else a page may show the last minute's."""
        from stonks.app.replay import book_strategies, replay_gate_check, run_replay
        from stonks.plans.books import mix_plan_running

        if mix_plan_running(state, portfolio_id) is not None:
            return GateCheck("recent_replay", True, "a fixed mix has no strategy to replay")
        try:
            report = run_replay(
                self._ctx,
                state,
                book_strategies(state, portfolio_id),
                kept=None if fresh else self._replays,
            )
        except Exception as exc:  # a replay that cannot run is shown, not hidden
            return GateCheck("recent_replay", False, f"the replay could not run: {exc}")
        return replay_gate_check(report)

    @staticmethod
    def _portfolio(state: SqliteState, principal: Principal, portfolio_id: str) -> Portfolio:
        try:
            return owned_portfolio(state, principal.scope, portfolio_id)
        except NotFound as exc:
            raise NotFoundError(str(exc)) from exc

    @classmethod
    def _owned(cls, state: SqliteState, principal: Principal, portfolio_id: str) -> str:
        return cls._portfolio(state, principal, portfolio_id).id


def _provider(state: SqliteState, portfolio: Portfolio, configured: str) -> str:
    """The broker's plain name for a 503: the connection's provider, else the
    configured broker of the default book. Never a key or an account."""
    if portfolio.broker_connection_id:
        rows = state.sql(
            "SELECT provider FROM broker_connections WHERE id = ?",
            [portfolio.broker_connection_id],
        )
        if rows:
            return str(rows[0]["provider"])
    return configured


@contextlib.contextmanager
def _broker_session(
    context: AppContext, provider: str
) -> Iterator[tuple[UpstreamSession, TraderFactory]]:
    """The live preview's broker calls: each within ``[api]
    upstream_timeout_seconds``, else 503 ``upstream_unavailable`` naming
    ``provider`` (REQ-API-ERR-12), and the traders of linked portfolios.

    A trader reads the state database for as long as it is used (the live
    stage, IBKR's contract cache), and SQLite refuses the request's connection
    on the session's thread. So each trader gets a connection of its own, made
    on that thread and closed there after the broker."""
    from stonks.app.upstream import UpstreamSession
    from stonks.production.settings_builder import connection_traders

    states: list[SqliteState] = []

    def open_trader(account: Portfolio) -> Any:
        state = SqliteState(context.settings.state.path)
        states.append(state)
        return connection_traders(state, context.settings.lake.path)(account)

    def close_states() -> None:
        for state in states:
            state.close()

    with UpstreamSession(provider, timeout=context.settings.api.upstream_timeout_seconds) as calls:
        try:
            yield calls, open_trader
        finally:
            calls.later(close_states)


def _path_view(path: RealMoneyPath, calendar: str) -> RealMoneyPathView:
    return RealMoneyPathView(
        portfolio_id=path.portfolio_id,
        stage=path.stage,
        next_key=path.next_key,
        ready=path.ready,
        items=[PathItemView.model_validate(i, from_attributes=True) for i in path.items],
        first_real_order=path.first_real_order,
        first_real_order_sessions=path.first_real_order_sessions,
        calendar=calendar if path.first_real_order is not None else None,
        owner_steps=[
            OwnerStepView.model_validate(st, from_attributes=True) for st in path.owner_steps
        ],
    )


def _profile_view(p: AccountProfile) -> AccountProfileView:
    return AccountProfileView(
        portfolio_id=p.portfolio_id,
        jurisdiction=p.jurisdiction,
        account_type=p.account_type,
        client_class=p.client_class,
        base_currency=p.base_currency,
        fx_policy=p.fx_policy,
        wash_sale_mode=p.wash_sale_mode,
        allow_short=p.allow_short,
        day_trading_rule=p.day_trading_rule,
        day_trading_confirmed_on=None
        if p.day_trading_confirmed_on is None
        else date.fromisoformat(p.day_trading_confirmed_on),
    )


def _unprotected_views(
    found: list[UnprotectedPosition], share_per_unit: dict[str, float]
) -> list[UnprotectedPositionView]:
    """Largest share first, the ones with no price last."""
    views = [
        UnprotectedPositionView(
            ticker=p.ticker,
            holder=p.holder,
            quantity=p.quantity,
            covered=p.covered,
            share_of_portfolio=share_per_unit[p.ticker] * p.uncovered
            if p.ticker in share_per_unit
            else None,
            reason=p.reason,
            detail=p.detail,
            since=p.since,
        )
        for p in found
    ]
    return sorted(views, key=lambda v: (-(v.share_of_portfolio or 0.0), v.ticker, v.holder))


def _kept_preview(report: dict[str, Any] | None) -> PromotionPreviewView | None:
    """The preview stored with a gate report. One an older release wrote in
    another shape reads as none: the history always loads."""
    raw = (report or {}).get("preview")
    if raw is None:
        return None
    try:
        return PromotionPreviewView.model_validate(raw)
    except ValueError:
        return None


def _order_check_view(c: OrderCheck) -> OrderCheckView:
    return OrderCheckView(
        order_type=c.order_type,  # type: ignore[arg-type]
        ticker=c.ticker,
        quantity=c.quantity,
        passed=c.passed,
        detail=c.detail,
        checked_at=c.checked_at,
    )


def _stage_view(
    state: SqliteState, portfolio_id: str, days: int, route: BrokerRoute
) -> LiveStageView:
    stage = get_stage(state, portfolio_id)
    stay = stage_since(state, portfolio_id) if stage == PRACTICE else None
    checks = latest_order_checks(state, portfolio_id, since=stay) if stay is not None else {}
    held = not route.test_account and trades_real_money(stage)
    changes = stage_history(state, portfolio_id, limit=50)
    names = actor_names(state, (c.actor for c in changes))
    return LiveStageView(
        portfolio_id=portfolio_id,
        stage=stage,
        next_stage=next_stage(stage, test_account=route.test_account),
        path=list(stage_path(test_account=route.test_account)),
        order_checks=(
            OrderChecksView(
                broker=route.name,
                order_types=list(route.checked_orders),
                checks=[_order_check_view(checks[k]) for k in route.checked_orders if k in checks],
            )
            if stage == PRACTICE
            else None
        ),
        first_orders_left=first_orders_left(state, portfolio_id) if held else None,
        real_money=trades_real_money(stage),
        history=[
            StageChangeView(
                id=c.id,
                from_stage=c.from_stage,
                to_stage=c.to_stage,
                direction=c.direction,
                actor=c.actor,
                actor_name=names.get(c.actor),
                reason=c.reason,
                gate_report=c.gate_report,
                preview=_kept_preview(c.gate_report),
                created_at=datetime.fromisoformat(c.created_at),
            )
            for c in changes
        ],
        days=[
            GateDayView.model_validate(g.as_dict())
            for g in gate_days(state, portfolio_id, limit=days)
        ],
        warnings=paper_algo_warnings(state, portfolio_id),
    )


def _adjustment(a: RiskAdjustment) -> AdjustmentView:
    return AdjustmentView(
        ticker=a.ticker,
        side=a.side,
        rule=a.rule,
        original_quantity=a.original_quantity,
        adjusted_quantity=a.adjusted_quantity,
        reason=a.reason,
    )


def _preview_view(p: LivePreview, stamp: BookStamp) -> LivePreviewView:
    account = p.account
    orders: list[PreviewOrderView] = []
    for o in p.orders:
        w = o.what_if
        orders.append(
            PreviewOrderView(
                client_id=o.client_id,
                ticker=o.ticker,
                side=o.side,
                quantity=o.quantity,
                order_type=o.order_type,
                limit_price=o.limit_price,
                time_in_force=o.time_in_force,
                position_effect=o.position_effect,
                strategy_id=o.strategy_id,
                notional=o.notional,
                what_if=None
                if w is None
                else WhatIfView(
                    initial_margin_change=w.initial_margin_change,
                    maintenance_margin_change=w.maintenance_margin_change,
                    equity_with_loan_after=w.equity_with_loan_after,
                    commission=w.commission,
                    commission_currency=w.commission_currency,
                    warning=w.warning,
                ),
                what_if_error=o.what_if_error,
                adjustments=[_adjustment(a) for a in o.adjustments],
            )
        )
    return LivePreviewView(
        **stamp.fields(),
        portfolio_id=p.portfolio_id,
        as_of=p.as_of,
        stage=p.stage,
        status=p.status,
        reason=p.reason,
        orders=orders,
        adjustments=[_adjustment(a) for a in p.adjustments],
        account=None
        if account is None
        else PreviewAccountView(
            equity=account.equity,
            cash=account.cash,
            settled_cash=account.settled_cash,
            available_funds=account.available_funds,
            buying_power=account.buying_power,
            currency=account.currency,
            account_type=account.account_type,
        ),
        allocation=p.allocation,
        what_if_available=p.what_if_available,
        transmitted=p.transmitted,
        notes=list(p.notes),
    )
