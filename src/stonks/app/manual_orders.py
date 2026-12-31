"""ManualOrdersService: place, preview, change and cancel your own orders
on your portfolios (roadmap 20.1) for the API, MCP and the CLI.

The checks and the execution live in :mod:`stonks.production.manual`. This
service decides who may act and on which book:

- a principal needs ``portfolio.trade`` and must own the portfolio (404
  otherwise, admins included);
- a book that trades real money also needs ``orders.live``, a fresh second
  factor, so an API token (MCP) or the assistant can never place one;
- the CLI acts as a bare scope (``service:cli`` or ``--user``). A real-money
  order from the shell needs ``confirm_live`` (the typed confirmation).

The book's risk policy is the tick's: the global policy tightened by the
owner's limits and the portfolio's own. Its broker is the one the tick
would use: the linked connection's trader for a broker portfolio, the
configured broker for the default portfolio at an external broker, else
simulated fills on the Stonks ledger.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, Role, Scope, owned_portfolio
from stonks.accounts import Portfolio as AccountPortfolio
from stonks.accounts.book import tighter_of
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.book_stamp import MODE_DESCRIPTION, BookStamped
from stonks.app.context import AppContext
from stonks.app.drain_gates import OrderGate, OrderHeld
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.manual_preview import (
    BrokerPreviewView,
    BrokerSilentError,
    broker_preview_view,
    within_broker_deadline,
)
from stonks.app.order_costs import order_costs
from stonks.app.price_currency import Priced, price_views
from stonks.app.serialize import UtcDatetime
from stonks.app.tick_summary import RiskAdjustmentView
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require, require_consent
from stonks.auth.principal import Principal
from stonks.config import Settings
from stonks.core.protocols import Broker
from stonks.execution.brokers.base import BrokerUnavailableError, close_broker
from stonks.execution.cost_estimate import OrderCostEstimate
from stonks.logging import get_logger
from stonks.production.asked_price import AskedPrice, asked_price
from stonks.production.fat_finger import LargeOrder
from stonks.production.live.stamp import BookStamps, ModeName, book_stamp
from stonks.production.manual import (
    CancelResult,
    LargeOrderUnconfirmed,
    ManualBook,
    ManualOrder,
    ManualOrderBusy,
    ManualOrderNotFound,
    ManualOrderRefused,
    ManualOrderType,
    ManualResult,
    ManualTimeInForce,
    cancel_order,
    change_manual_order,
    instrument_refusal,
    place_manual_order,
    plan_manual_order,
)
from stonks.production.manual_preview import broker_preview
from stonks.production.order_overrides import OVERRIDABLE_RULES, OverrideRefused, grant_override
from stonks.production.portfolio_broker import is_system_book, open_api_broker
from stonks.production.settings_builder import build_tick_settings
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.manual_orders")

#: What a person types in the CLI to place a real-money order.
LIVE_PHRASE = "PLACE LIVE ORDER"

#: The caller: a :class:`Principal` (API, MCP, assistant) or a bare
#: :class:`Scope` (the CLI).
Who = Scope | Principal

#: Opens the broker of a portfolio that trades at one.
BrokerOpener = Callable[[AccountPortfolio], Broker]

_TICKER = r"^[A-Za-z0-9][A-Za-z0-9._\-^=]{0,31}$"
_KEY = r"^[A-Za-z0-9_.\-]{1,64}$"


class ManualOrderRequest(BaseModel):
    """One order you place by hand. It goes through the kill switch, every
    halt and every risk rule of the book, like a strategy's order."""

    model_config = ConfigDict(extra="forbid")

    portfolio_id: str | None = Field(
        default=None, max_length=64, description="One of your portfolios. Default: your own book."
    )
    ticker: str = Field(pattern=_TICKER, description="Instrument id, e.g. AAPL.US")
    side: Literal["buy", "sell"]
    quantity: float = Field(gt=0, le=1e9)
    order_type: ManualOrderType = Field(
        default="market",
        description="market, limit, stop or stop_limit. A stop rests at the broker until the "
        "price reaches its trigger (REQ-EXEC-MAN-13).",
    )
    limit_price: float | None = Field(
        default=None, gt=0, description="Needed for a limit or stop-limit order."
    )
    trigger_price: float | None = Field(
        default=None,
        gt=0,
        description="The price that triggers a stop or stop-limit order: above the latest "
        "close for a buy, below it for a sell.",
    )
    time_in_force: ManualTimeInForce | None = Field(
        default=None,
        description="day (the session) or gtc (until cancelled, stops only). Default: the "
        "broker's own.",
    )
    reason: str = Field(min_length=3, max_length=500, description="Why you trade (recorded).")
    client_id: str | None = Field(
        default=None,
        pattern=_KEY,
        description="Your idempotency key. The same key places the order once.",
    )
    allow_reduce: bool = Field(
        default=False,
        description="Place a smaller order when a risk rule shrinks it. Off: the order is "
        "refused and the answer says what the rules allow.",
    )
    stop_price: float | None = Field(
        default=None,
        gt=0,
        description="A protective stop for this entry: below a buy, above a short sale. "
        "A book at a broker gets a stop order once the entry fills, where the broker can hold "
        "one (stop_note says when it cannot).",
    )
    target_price: float | None = Field(
        default=None, gt=0, description="Where you plan to take the profit (recorded)."
    )
    confirm_amount: float | None = Field(
        default=None,
        gt=0,
        description="A large order's amount typed back, in the portfolio currency "
        "(REQ-PORT-PRE-14). Needed when the preview's large_order is set.",
    )
    override_id: str | None = Field(
        default=None,
        pattern=_KEY,
        description="A one-time override (yours) that leaves one blocked rule out for this "
        "order (REQ-PORT-PRE-11). Used once, when the order is placed.",
    )


class OrderOverrideRequest(BaseModel):
    """Let one blocked manual order through once (REQ-PORT-PRE-11). The
    named rule is left out for that order only and the limit never
    changes. Every other rule, halt and the kill switch still apply."""

    model_config = ConfigDict(extra="forbid")

    portfolio_id: str = Field(max_length=64)
    ticker: str = Field(pattern=_TICKER)
    side: Literal["buy", "sell"]
    max_quantity: float = Field(gt=0, le=1e9, description="The largest order it covers.")
    rule: str = Field(
        pattern=r"^[a-z_]{1,64}$",
        description="The one rule to leave out: " + ", ".join(sorted(OVERRIDABLE_RULES)) + ".",
    )
    reason: str = Field(min_length=3, max_length=500, description="Why (audited).")
    ttl_minutes: int = Field(default=60, ge=5, le=1440, description="How long it can be used.")


class OrderOverrideView(BaseModel):
    id: str
    portfolio_id: str
    ticker: str
    side: Literal["buy", "sell"]
    max_quantity: float
    rule: str
    reason: str
    granted_by: str
    granted_at: UtcDatetime
    expires_at: UtcDatetime
    used_at: UtcDatetime | None = None
    used_by_order: str | None = None


class TradePlanRequest(BaseModel):
    """Size an entry from the risk you choose and the distance to the stop."""

    model_config = ConfigDict(extra="forbid")

    portfolio_id: str | None = Field(default=None, max_length=64)
    ticker: str = Field(pattern=_TICKER)
    side: Literal["buy", "sell"]
    stop_price: float = Field(gt=0)
    target_price: float | None = Field(default=None, gt=0)
    entry_price: float | None = Field(
        default=None, gt=0, description="Your entry, e.g. a limit. Default: the latest close."
    )
    risk_percent: float | None = Field(
        default=None, gt=0, le=100, description="Risk as a percent of the book's value."
    )
    risk_amount: float | None = Field(
        default=None, gt=0, description="Risk as an amount in the book's currency."
    )


class TradePlanView(Priced):
    ticker: str
    side: Literal["buy", "sell"]
    entry_price: float
    entry_is_close: bool = Field(description="The entry is the latest close.")
    stop_price: float
    target_price: float | None
    equity: float = Field(description="The book's value at the latest closes.")
    cash: float
    risk_budget: float = Field(description="The risk you chose, as an amount.")
    risk_per_share: float
    quantity: int = Field(description="Whole shares whose loss at the stop fits the risk.")
    risk_amount: float = Field(description="The loss at the stop for that quantity.")
    notional: float
    reward_risk: float | None = Field(description="The gain at the target over the risk.")
    capped_by: Literal["cash"] | None = Field(description="cash: the cash cut the size.")
    note: str | None = None


class ManualOrderChange(BaseModel):
    """A new quantity or limit for one of your working manual orders. It is
    cancelled at the broker and replaced by a new order."""

    model_config = ConfigDict(extra="forbid")

    portfolio_id: str | None = Field(default=None, max_length=64)
    quantity: float | None = Field(default=None, gt=0, le=1e9)
    limit_price: float | None = Field(default=None, gt=0)
    reason: str = Field(min_length=3, max_length=500)
    allow_reduce: bool = False
    confirm_amount: float | None = Field(
        default=None,
        gt=0,
        description="A large replacement's amount typed back, in the portfolio currency.",
    )


class OrderCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portfolio_id: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=3, max_length=500)


class LargeOrderView(BaseModel):
    """A large opening order (REQ-PORT-PRE-14): type ``notional`` back as
    ``confirm_amount`` to place it."""

    notional: float = Field(description="The order's value in the portfolio currency.")
    quantity: float | None = Field(
        default=None, description="The order's size in shares (REQ-EXEC-MAN-14)."
    )
    currency: str
    equity: float = Field(description="The portfolio's value it was compared with.")
    median: float | None = Field(default=None, description="Your median manual order.")
    reasons: list[str]


class ManualOrderResult(Priced):
    client_id: str
    portfolio_id: str
    ticker: str
    side: Literal["buy", "sell"]
    order_type: ManualOrderType
    limit_price: float | None
    trigger_price: float | None = Field(default=None, description="A stop order's trigger.")
    time_in_force: ManualTimeInForce | None = None
    status: Literal["preview", "pending", "filled", "partially_filled", "rejected", "cancelled"]
    requested_quantity: float
    quantity: float = Field(description="What was placed (smaller when allow_reduce applied).")
    reference_price: float = Field(description="The latest close the order was checked at.")
    fill_price: float | None = Field(default=None, description="The average fill price so far.")
    filled_quantity: float = Field(
        default=0.0,
        description="What has filled so far. A partly filled order shows the rest as working "
        "(REQ-EXEC-ORD-10).",
    )
    reason: str | None = Field(
        default=None,
        description="Why it ended in its status. In a preview: why it would not fill "
        "(fills_now is false).",
    )
    fills_now: bool | None = Field(
        default=None,
        description="A preview of a simulated portfolio: false when the limit does not meet the "
        "last close, so placing it would only be refused. Null at a broker, where it can wait.",
    )
    price_limit: float | None = Field(
        default=None,
        description="The worst price the order may trade at, when the price band set or "
        "tightened it. order_type and limit_price are what you asked for.",
    )
    adjustments: list[RiskAdjustmentView] = Field(default_factory=list)
    duplicate: bool = Field(default=False, description="The client id was placed before.")
    halt: str | None = Field(default=None, description="A halt that limits the book.")
    mode: ModeName = Field(description=MODE_DESCRIPTION)
    live: bool = Field(
        description="The book trades real money (LIVE). A broker portfolio counts at any "
        "stage: placing in a broker account takes the second factor."
    )
    stop_price: float | None = Field(default=None, description="The protective stop planned.")
    target_price: float | None = None
    reward_risk: float | None = Field(
        default=None, description="The gain at the target over the loss at the stop."
    )
    protective_stop: str | None = Field(
        default=None, description="The client id of the stop order placed at the broker."
    )
    stop_note: str | None = Field(
        default=None,
        description="Why this broker cannot hold the planned stop, in one sentence that names "
        "it (eToro, Alpaca). The stop is then only recorded, and nothing sells at it.",
    )
    estimated_costs: OrderCostEstimate | None = Field(
        default=None,
        description="The cost model's estimate of spread, impact and fees (REQ-UX-MONEY-8).",
    )
    large_order: LargeOrderView | None = Field(
        default=None, description="Set when the order needs its amount typed to place it."
    )
    broker: BrokerPreviewView | None = Field(
        default=None,
        description="A preview of a book at a broker: its commission, margin, buying power and "
        "latest quote (REQ-EXEC-MAN-11, REQ-EXEC-MAN-12).",
    )


class OrderCancelResult(BookStamped):
    client_id: str
    status: str
    cancelled: bool


def _scope(who: Who) -> Scope:
    return who.scope if isinstance(who, Principal) else who


class ManualOrdersService:
    def __init__(
        self,
        context: AppContext,
        *,
        brokers: BrokerOpener | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._brokers = brokers
        self._clock = clock or (lambda: datetime.now(UTC))
        #: Closed while the app prepares to restart: no order is sent then,
        #: and one being sent holds the restart until its answer is stored
        #: (docs/design/auto-deploy.md section 12.5). The services share one.
        self.order_gate = OrderGate()
        #: Keeps an order that arrives while the gate is closed as a held
        #: draft and returns its id (``OrderDraftService.hold``, REQ-OPS-CD-51).
        self.hold_draft: Callable[[Principal, ManualOrderRequest], str | None] | None = None

    # ---- entry points --------------------------------------------------------------

    def place(
        self,
        who: Who,
        body: ManualOrderRequest,
        *,
        confirm_live: bool = False,
        whole_fund: str | None = None,
    ) -> ManualOrderResult:
        """Place the order. ``whole_fund``: the broad fund a fixed mix plan
        may hold whole, which only the plans service passes for its own buy
        (REQ-PORT-RULE-5)."""
        if self.order_gate.closed:
            self._hold(who, body)
        with self.order_gate.send():
            return self._place(
                who, body, preview=False, confirm_live=confirm_live, whole_fund=whole_fund
            )

    def _hold(self, who: Who, body: ManualOrderRequest) -> None:
        """The app prepares to restart: nothing is sent. A person's order
        waits as a held draft they confirm again after the update."""
        draft_id: str | None = None
        if isinstance(who, Principal) and self.hold_draft is not None:
            try:
                draft_id = self.hold_draft(who, body)
            except (PermissionDenied, NotFoundError, ValidationError):
                raise
            except Exception as exc:  # still refused, only without a draft
                _log.warning("manual_order.hold_failed", error=str(exc))
        raise OrderHeld(draft_id)

    def plan(self, who: Who, body: TradePlanRequest) -> TradePlanView:
        """A whole-share size from the chosen risk and the stop. Reads the
        book (its broker too) and places nothing."""
        if (body.risk_percent is None) == (body.risk_amount is None):
            raise ValidationError("give one of risk_percent or risk_amount")
        with self._ctx.state() as state:
            account = self._portfolio(state, who, body.portfolio_id)
            book = self._book(state, account)
            tick = build_tick_settings(self._ctx.settings, [])
            with self._ctx.lake() as lake, closing_broker(book.broker):
                try:
                    plan = plan_manual_order(
                        state,
                        lake,
                        book,
                        tick,
                        ticker=body.ticker.upper(),
                        side=body.side,
                        stop_price=body.stop_price,
                        target_price=body.target_price,
                        entry_price=body.entry_price,
                        risk_percent=body.risk_percent,
                        risk_amount=body.risk_amount,
                        now=self._clock(),
                    )
                except ManualOrderRefused as exc:
                    raise ValidationError(str(exc)) from None
        size = plan.size
        view = TradePlanView(
            ticker=plan.ticker,
            side=plan.side,
            entry_price=plan.entry_price,
            entry_is_close=plan.entry_is_close,
            stop_price=plan.stop_price,
            target_price=plan.target_price,
            equity=plan.equity,
            cash=plan.cash,
            risk_budget=size.risk_budget,
            risk_per_share=size.risk_per_share,
            quantity=size.quantity,
            risk_amount=size.risk_amount,
            notional=size.notional,
            reward_risk=size.reward_risk,
            capped_by=size.capped_by,
            note=size.note,
        )
        price_views(self._ctx, [view], portfolio_id=account.id)
        return view

    def preview(self, who: Who, body: ManualOrderRequest) -> ManualOrderResult:
        """Every check, nothing placed. Needs no second factor, even for a
        real-money book, because it cannot trade. At a broker it keeps the
        ``[api] upstream_timeout_seconds`` deadline (REQ-EXEC-MAN-19)."""

        def run() -> ManualOrderResult:
            return self._place(who, body, preview=True, confirm_live=True)

        with self._ctx.state() as state:
            at_broker = self._at_broker(self._portfolio(state, who, body.portfolio_id))
        if not at_broker:
            return run()
        return within_broker_deadline(run, timeout=self._ctx.settings.api.upstream_timeout_seconds)

    def local_preview(self, who: Who, body: ManualOrderRequest) -> ManualOrderResult | None:
        """:meth:`preview` for a book with simulated fills, or ``None`` for a
        book at a broker, whose preview asks the broker over the network (a
        caller that must not wait, like a chat turn, skips it)."""
        with self._ctx.state() as state:
            if self._at_broker(self._portfolio(state, who, body.portfolio_id)):
                return None
        return self._place(who, body, preview=True, confirm_live=True)

    def change(
        self, who: Who, client_id: str, body: ManualOrderChange, *, confirm_live: bool = False
    ) -> ManualOrderResult:
        with self.order_gate.send():
            return self._change(who, client_id, body, confirm_live=confirm_live)

    def _change(
        self, who: Who, client_id: str, body: ManualOrderChange, *, confirm_live: bool = False
    ) -> ManualOrderResult:
        if body.quantity is None and body.limit_price is None:
            raise ValidationError("give a new quantity or a new limit price")
        with self._ctx.state() as state:
            account = self._portfolio(state, who, body.portfolio_id)
            live = self._live(state, account)
            closes = self._change_closes(state, account, client_id, body.quantity)
            self._authorize(state, who, live, confirm_live, account=account, closes=closes)
            book = self._book(state, account)
            tick = build_tick_settings(self._ctx.settings, [])
            with self._ctx.lake() as lake, closing_broker(book.broker):
                try:
                    result = change_manual_order(
                        state,
                        lake,
                        client_id,
                        book,
                        tick,
                        actor=_scope(who).actor,
                        reason=body.reason,
                        quantity=body.quantity,
                        limit_price=body.limit_price,
                        allow_reduce=body.allow_reduce,
                        confirm_amount=body.confirm_amount,
                        now=self._clock(),
                    )
                except ManualOrderNotFound as exc:
                    raise NotFoundError(str(exc)) from None
                except LargeOrderUnconfirmed as exc:
                    raise _large(exc, account.base_currency) from None
                except ManualOrderRefused as exc:
                    raise _conflict(exc) from None
            return self._view(
                state, result, account.id, live, _as_order(state, result), account.base_currency
            )

    def cancel(
        self, who: Who, client_id: str, body: OrderCancelRequest, *, confirm_live: bool = False
    ) -> OrderCancelResult:
        """Cancel one working order of your portfolio (yours or a
        strategy's). Cancelling only lowers risk, so no second factor."""
        with self._ctx.state() as state:
            account = self._portfolio(state, who, body.portfolio_id)
            self._authorize(state, who, False, confirm_live, account=account, closes=True)
            broker = self._broker(account)
            try:
                result: CancelResult = cancel_order(
                    state,
                    account.id,
                    client_id,
                    broker=broker,
                    actor=_scope(who).actor,
                    reason=body.reason,
                )
            except ManualOrderNotFound as exc:
                raise NotFoundError(str(exc)) from None
            except ManualOrderRefused as exc:
                raise _conflict(exc) from None
            finally:
                close_broker(broker)
            stamp = BookStamps(state, self._ctx.settings).get(
                account.id, _strategy_of(state, client_id)
            )
        return OrderCancelResult(
            client_id=result.client_id,
            status=result.status,
            cancelled=result.cancelled,
            **stamp.fields(),
        )

    def grant_override(self, who: Principal, body: OrderOverrideRequest) -> OrderOverrideView:
        """Let one blocked order through once in your own portfolio
        (REQ-PORT-PRE-11): a fresh second factor, a reason and an audit row.
        Anyone else's portfolio is a 404, for admins too."""
        require(who, Permission.RISK_OVERRIDE)
        with self._ctx.state() as state:
            self._portfolio(state, who, body.portfolio_id)
            try:
                granted = grant_override(
                    state,
                    portfolio_id=body.portfolio_id,
                    ticker=body.ticker,
                    side=body.side,
                    max_quantity=body.max_quantity,
                    rule=body.rule,
                    reason=body.reason,
                    actor=who.scope.actor,
                    now=self._clock(),
                    ttl=timedelta(minutes=body.ttl_minutes),
                )
            except OverrideRefused as exc:
                raise ValidationError(str(exc)) from None
        _log.info(
            "manual_order.override_granted",
            override_id=granted.id,
            portfolio_id=granted.portfolio_id,
            rule=granted.rule,
            actor=granted.granted_by,
        )
        return OrderOverrideView(**dataclasses.asdict(granted))

    # ---- internals -------------------------------------------------------------------

    def _place(
        self,
        who: Who,
        body: ManualOrderRequest,
        *,
        preview: bool,
        confirm_live: bool,
        whole_fund: str | None = None,
    ) -> ManualOrderResult:
        if body.order_type in ("limit", "stop_limit") and body.limit_price is None:
            raise ValidationError(f"a {body.order_type} order needs limit_price")
        if body.order_type in ("market", "stop") and body.limit_price is not None:
            raise ValidationError(f"a {body.order_type} order takes no limit_price")
        with self._ctx.state() as state:
            account = self._portfolio(state, who, body.portfolio_id)
            live = self._live(state, account)
            closes = self._closes(state, account, body.ticker, body.side, body.quantity)
            self._authorize(
                state, who, live and not preview, confirm_live, account=account, closes=closes
            )
            book = self._book(state, account)
            tick = build_tick_settings(self._ctx.settings, [])
            order = ManualOrder(
                portfolio_id=account.id,
                ticker=body.ticker.upper(),
                side=body.side,
                quantity=body.quantity,
                reason=body.reason.strip(),
                actor=_scope(who).actor,
                order_type=body.order_type,
                limit_price=body.limit_price,
                client_key=body.client_id,
                allow_reduce=body.allow_reduce,
                stop_price=body.stop_price,
                target_price=body.target_price,
                confirm_amount=body.confirm_amount,
                trigger_price=body.trigger_price,
                time_in_force=body.time_in_force,
                override_id=body.override_id,
                whole_fund=whole_fund,
            )
            now = self._clock()
            at_broker: BrokerPreviewView | None = None
            with self._ctx.lake() as lake, closing_broker(book.broker):
                try:
                    result = place_manual_order(
                        state, lake, order, book, tick, preview=preview, now=now
                    )
                except LargeOrderUnconfirmed as exc:
                    raise _large(exc, account.base_currency) from None
                except ManualOrderRefused as exc:
                    raise _conflict(exc) from None
                if book.broker is not None and result.order is not None:
                    at_broker = broker_preview_view(
                        broker_preview(
                            book.broker,
                            result.order,
                            result.live_context,
                            lake,
                            currency=account.base_currency,
                            as_of=now.date(),
                        )
                    )
            view = self._view(state, result, account.id, live, order, account.base_currency)
            return view.model_copy(update={"broker": at_broker})

    def _portfolio(
        self, state: SqliteState, who: Who, portfolio_id: str | None
    ) -> AccountPortfolio:
        scope = _scope(who)
        if isinstance(who, Principal):
            require(who, Permission.PORTFOLIO_TRADE)
        elif not (scope.is_service or Role(scope.role).can_trade):
            raise PermissionDenied("manual orders need a role that can trade")
        pid = portfolio_id or self._default_portfolio(state, scope)
        try:
            account = owned_portfolio(state, scope, pid)
        except NotFound as exc:
            raise NotFoundError(str(exc)) from None
        if account.status != "active":
            raise ConflictError(f"portfolio {account.id} is {account.status}")
        return account

    def _default_portfolio(self, state: SqliteState, scope: Scope) -> str:
        if scope.is_service:
            raise ValidationError("name the portfolio (portfolio_id)")
        rows = state.sql(
            "SELECT id FROM portfolios WHERE owner_id = ? AND status = 'active'"
            " ORDER BY id != ?, created_at, id LIMIT 1",
            [scope.user_id, DEFAULT_PORTFOLIO_ID],
        )
        if not rows:
            raise NotFoundError("you have no portfolio yet")
        return str(rows[0]["id"])

    def _authorize(
        self,
        state: SqliteState,
        who: Who,
        live: bool,
        confirm_live: bool,
        *,
        account: AccountPortfolio,
        closes: bool = False,
    ) -> None:
        """Real money asks a fresh second factor for every order. Opening a
        position also asks the current notices accepted, paper included, and
        the account checks (REQ-ACCT-REG-5, REQ-ACCT-REG-20); ``closes``
        (the order only closes one) does not."""
        if not closes and isinstance(who, Principal):
            require_consent(who)
        if not live:
            return
        if isinstance(who, Principal):
            require(who, Permission.ORDER_LIVE)
        elif not confirm_live:
            raise PermissionDenied(f"this book trades real money: confirm by typing {LIVE_PHRASE}")
        if closes:
            return
        from stonks.accounts.real_money import require_real_money
        from stonks.production.live.real_money import portfolio_trades_real_money

        require_real_money(
            state,
            who.user_id,
            self._ctx.settings.accounts.signup.versions,
            # A book that has traded before goes on (a broker book may trade
            # real money before it has a live stage).
            continuing=portfolio_trades_real_money(state, self._ctx.settings, account.id)
            or bool(state.sql("SELECT 1 FROM orders WHERE portfolio_id = ? LIMIT 1", [account.id])),
        )

    def only_closes(
        self,
        state: SqliteState,
        who: Who,
        portfolio_id: str,
        *,
        ticker: str,
        side: str,
        quantity: float,
    ) -> bool:
        """The order would only close a position of your portfolio."""
        account = self._portfolio(state, who, portfolio_id)
        return self._closes(state, account, ticker, side, quantity)

    def _closes(
        self, state: SqliteState, account: AccountPortfolio, ticker: str, side: str, quantity: float
    ) -> bool:
        """The order only closes a position. A book without shorts never
        sells more than it holds, so any sell there closes."""
        if side == "sell" and not account.allow_short:
            return True
        from stonks.production.tick import _load_or_seed_portfolio

        positions = _load_or_seed_portfolio(state, 0.0, account.id).positions
        held = float(positions.get(ticker.upper(), 0.0))
        return (held if side == "sell" else -held) >= quantity

    def _change_closes(
        self,
        state: SqliteState,
        account: AccountPortfolio,
        client_id: str,
        quantity: float | None,
    ) -> bool:
        rows = state.sql(
            "SELECT ticker, side, quantity FROM orders WHERE client_id = ? AND portfolio_id = ?",
            [client_id, account.id],
        )
        if not rows:
            return False
        row = rows[0]
        wanted = float(row["quantity"] if quantity is None else quantity)
        return self._closes(state, account, row["ticker"], row["side"], wanted)

    def _live(self, state: SqliteState, account: AccountPortfolio) -> bool:
        """Whether orders in ``account`` are real money: the book's LIVE
        stamp (its live stage, or the default book on a live system broker,
        ``production/live/stamp.py``). A broker portfolio counts as real
        money here at any stage: placing in a broker account always takes
        the second factor."""
        if account.kind == "broker":
            return True
        return book_stamp(state, self._ctx.settings, account.id).live

    def book(self, state: SqliteState, account: AccountPortfolio) -> ManualBook:
        """The book a person's orders trade in, as the tick sees it: the
        tick's risk policy and broker (the planner uses it too). The caller
        closes ``book.broker`` when done (:func:`closing_broker`)."""
        return self._book(state, account)

    def _risk(self, state: SqliteState, account: AccountPortfolio) -> Any:
        """The book's risk policy: the default, tightened by the owner's and
        the portfolio's own."""
        row = state.sql(
            "SELECT u.risk_policy_json FROM portfolios p"
            " JOIN users u ON u.id = p.owner_id WHERE p.id = ?",
            [account.id],
        )[0]
        return tighter_of(
            self._ctx.settings.production.risk,
            json.loads(row["risk_policy_json"] or "{}") or None,
            account.risk_policy,
        )

    def instrument_refusal(
        self, who: Who, portfolio_id: str | None, ticker: str, side: str, quantity: float
    ) -> str | None:
        """Why the portfolio may not open ``ticker``, or None: its tradable
        scope, its broker route and the exchange's hours, the check a manual
        order runs first (REQ-EXEC-MAN-16). It makes no broker call, so a
        chat turn can run it before it suggests an order (CHAT-SAFE-11). An
        order that only closes a position passes, as in a manual order."""
        ticker = ticker.upper()
        with self._ctx.state() as state:
            account = self._portfolio(state, who, portfolio_id)
            if self._closes(state, account, ticker, side, quantity):
                return None
            risk = self._risk(state, account)
            route = book_route(state, self._ctx.settings, account)
        with self._ctx.lake() as lake:
            classes = lake.get_asset_classes([ticker])
        return instrument_refusal(risk, ticker, classes, route, route_pins(route))

    def _book(self, state: SqliteState, account: AccountPortfolio) -> ManualBook:
        row = state.sql("SELECT paper_of FROM portfolios WHERE id = ?", [account.id])[0]
        settings = self._ctx.settings
        risk = self._risk(state, account)
        route = book_route(state, settings, account)
        return ManualBook(
            portfolio_id=account.id,
            owner_id=account.owner_id,
            risk=risk,
            initial_cash=(
                float(account.initial_cash)
                if account.initial_cash is not None
                else float(settings.production.initial_cash)
            ),
            allow_short=account.allow_short,
            parent_id=row["paper_of"],
            broker=self._broker(account),
            live=self._live(state, account),
            currency=account.base_currency if self._at_broker(account) else None,
            fat_finger=settings.production.fat_finger,
            route=route,
            route_pins=route_pins(route),
        )

    def _at_broker(self, account: AccountPortfolio) -> bool:
        """Whether orders in ``account`` go to a broker, not to simulated fills."""
        return account.kind == "broker" or is_system_book(self._ctx.settings, account.id)

    def _broker(self, account: AccountPortfolio) -> Broker | None:
        if not self._at_broker(account):
            return None
        if self._brokers is not None:
            return self._brokers(account)
        return api_broker(self._ctx, account)

    def _view(
        self,
        state: SqliteState,
        result: ManualResult,
        portfolio_id: str,
        live: bool,
        order: ManualOrder,
        currency: str,
    ) -> ManualOrderResult:
        mode = book_stamp(state, self._ctx.settings, portfolio_id).mode
        rows = state.sql(
            "SELECT ticker, side, order_type, limit_price, stop_price, time_in_force, tick_id,"
            " decision_context_json FROM orders WHERE client_id = ?",
            [result.client_id],
        )
        row: dict[str, Any] = dict(rows[0]) if rows else {}
        # what you asked for, apart from the limit the price band puts on it
        sent = result.order
        asked = (
            asked_price(
                row["order_type"],
                row["limit_price"],
                ticker=row["ticker"],
                tick_id=row["tick_id"],
                context=row["decision_context_json"],
            )
            if row
            else asked_price(
                sent.order_type,
                sent.limit_price,
                ticker=sent.ticker,
                tick_id=None,
                context=sent.decision_context,
            )
            if sent is not None
            else AskedPrice(order.order_type, order.limit_price)
        )
        view = ManualOrderResult(
            client_id=result.client_id,
            portfolio_id=portfolio_id,
            ticker=row.get("ticker") or order.ticker,
            side=row.get("side") or order.side,
            order_type=asked.order_type,  # type: ignore[arg-type]
            limit_price=asked.limit_price,
            price_limit=asked.price_limit,
            fills_now=result.fills_now,
            trigger_price=row["stop_price"] if row else order.trigger_price,
            time_in_force=(row["time_in_force"] if row else order.time_in_force) or None,
            status=result.status,
            requested_quantity=result.requested_quantity,
            quantity=result.quantity,
            reference_price=result.reference_price,
            fill_price=result.fill_price,
            filled_quantity=_filled(state, result.client_id) if rows else 0.0,
            reason=result.reason,
            adjustments=[RiskAdjustmentView(**a) for a in result.adjustments],
            duplicate=result.duplicate,
            halt=result.halt,
            mode=mode,
            live=live,
            stop_price=result.stop_price,
            target_price=result.target_price,
            reward_risk=result.reward_risk,
            protective_stop=result.protective_stop,
            stop_note=result.stop_note,
            estimated_costs=order_costs(
                self._ctx, [row.get("ticker") or order.ticker], self._clock().date()
            ).estimate(
                side=row.get("side") or order.side,
                quantity=result.quantity,
                price=asked.limit_price
                or (row["stop_price"] if row else order.trigger_price)
                or result.reference_price,
                ticker=row.get("ticker") or order.ticker,
            ),
            large_order=_large_view(result.large_order, currency),
        )
        price_views(self._ctx, [view])
        return view


def _filled(state: SqliteState, client_id: str) -> float:
    """What has filled of an order so far."""
    rows = state.sql(
        "SELECT COALESCE(SUM(quantity), 0) AS qty FROM fills WHERE order_client_id = ?",
        [client_id],
    )
    return float(rows[0]["qty"])


def _strategy_of(state: SqliteState, client_id: str) -> str | None:
    """The strategy behind an order (``None`` for a manual one)."""
    rows = state.sql("SELECT strategy_id FROM orders WHERE client_id = ?", [client_id])
    return rows[0]["strategy_id"] if rows else None


@contextmanager
def closing_broker(broker: object | None) -> Iterator[None]:
    """Close a broker built for this request when it is done, so the next
    request can open the API's client id again (roadmap 19.17)."""
    try:
        yield
    finally:
        close_broker(broker)


def book_route(state: SqliteState, settings: Settings, account: AccountPortfolio) -> str | None:
    """The broker kind or provider ``account`` trades through, read without
    opening it, or ``None`` for simulated money."""
    if is_system_book(settings, account.id):
        return settings.brokers.kind
    if account.kind != "broker":
        return None
    rows = state.sql(
        "SELECT c.provider FROM portfolios p"
        " JOIN broker_connections c ON c.id = p.broker_connection_id WHERE p.id = ?",
        [account.id],
    )
    return str(rows[0]["provider"]) if rows else None


def route_pins(route: str | None) -> frozenset[str]:
    """The tickers the owner pinned to an instrument id (eToro only)."""
    if route != "etoro":
        return frozenset()
    from stonks.connections.settings import ConnectionsConfig

    return frozenset(ConnectionsConfig.load().etoro.instrument_overrides)


def api_broker(context: AppContext, account: AccountPortfolio) -> Broker | None:
    """The broker ``account`` trades at, on the API's session
    (:func:`~stonks.production.portfolio_broker.open_api_broker`), or
    ``None`` for simulated money. Why it cannot be opened comes back in
    words for a person. The caller checked the owner and closes the broker."""
    try:
        broker = open_api_broker(context.settings, account.id)
    except (BrokerUnavailableError, ConnectionError, TimeoutError):
        raise BrokerSilentError from None  # opened before anything is sent
    except Exception as exc:
        raise ConflictError(f"the broker of portfolio {account.id} cannot trade: {exc}") from None
    if broker is None and account.kind == "broker":
        raise ConflictError(
            "this portfolio comes from imported statements, so it is read only"
            " and has no trading account at a broker"
        )
    return broker


def _as_order(state: SqliteState, result: ManualResult) -> ManualOrder:
    """The recorded order behind ``result`` (a change's replacement)."""
    row = state.sql("SELECT * FROM orders WHERE client_id = ?", [result.client_id])[0]
    return ManualOrder(
        portfolio_id=row["portfolio_id"],
        ticker=row["ticker"],
        side=row["side"],
        quantity=float(row["quantity"]),
        reason=row["manual_reason"] or "",
        actor=row["placed_by"] or "",
        order_type=row["order_type"],
        limit_price=row["limit_price"],
        trigger_price=row["stop_price"],
        time_in_force=row["time_in_force"] if row["time_in_force"] in ("day", "gtc") else None,
    )


class OrderRefusedError(ConflictError):
    """A manual order failed a check (409 ``order_refused``). The problem
    body lists what the risk rules would have done (``risk_adjustments``),
    and names the halt that refused it (``halt``: id, kind, scope, target,
    REQ-API-WRITE-7). When one ticket field is to blame (a ticker with no
    recent price, a fraction at a whole-share broker), ``field`` names it so
    the console shows the reason next to it (REQ-EXEC-MAN-15)."""

    code = "order_refused"

    def __init__(
        self,
        message: str,
        adjustments: tuple[dict[str, Any], ...] = (),
        halt: dict[str, Any] | None = None,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.adjustments = [dict(a) for a in adjustments]
        self.halt = dict(halt) if halt else None
        self.field = field

    def problem_extensions(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.adjustments:
            out["risk_adjustments"] = self.adjustments
        if self.halt:
            out["halt"] = self.halt
        if self.field:
            out["field"] = self.field
        return out


class OrderBusyError(OrderRefusedError):
    """Another send of the same portfolio was still running. Nothing was
    written or sent, so the same order can be sent again in a moment."""


class LargeOrderUnconfirmedError(ConflictError):
    """A large opening order without its amount typed back (409
    ``large_order_unconfirmed``, REQ-PORT-PRE-14). The problem body carries
    ``large_order``: the amount to type, the currency and why."""

    code = "large_order_unconfirmed"

    def __init__(self, message: str, large: LargeOrderView) -> None:
        super().__init__(message)
        self.large = large

    def problem_extensions(self) -> dict[str, Any]:
        return {"large_order": self.large.model_dump()}


def _large_view(large: LargeOrder | None, currency: str) -> LargeOrderView | None:
    if large is None:
        return None
    return LargeOrderView(
        notional=round(large.notional, 2),
        quantity=large.quantity,
        currency=currency,
        equity=round(large.equity, 2),
        median=round(large.median, 2) if large.median is not None else None,
        reasons=list(large.reasons),
    )


def _large(exc: LargeOrderUnconfirmed, currency: str) -> LargeOrderUnconfirmedError:
    view = _large_view(exc.large, currency)
    assert view is not None
    return LargeOrderUnconfirmedError(str(exc), view)


def _conflict(exc: ManualOrderRefused) -> OrderRefusedError:
    kind = OrderBusyError if isinstance(exc, ManualOrderBusy) else OrderRefusedError
    return kind(str(exc), exc.adjustments, exc.halt, exc.field)
