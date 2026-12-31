"""ExecutionService (roadmap 23.16): execution algos per portfolio and the
rebalancing planner, for the API, MCP and the CLI.

- Reading the algo catalog, a portfolio's algo settings, its parent orders
  and a rebalancing plan needs ``read`` on a portfolio you own. A plan
  writes and sends nothing.
- Changing a portfolio's algo setting needs ``portfolio.manage``.
- Confirming a plan needs ``portfolio.trade``: it writes one order ticket
  per trade, each waiting for approval (``hold = approve_mode``). Approving
  still needs a fresh second factor in the web app (or the typed phrase in
  the CLI), so MCP and API tokens can plan and confirm but never send.
- The CLI passes a bare :class:`Scope` instead of a principal.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, Scope, owned_portfolio
from stonks.accounts import Portfolio as AccountPortfolio
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.manual_orders import BrokerOpener, closing_broker
from stonks.app.order_costs import taxed_costs
from stonks.app.price_currency import Priced, price_views, shared_currency
from stonks.app.serialize import UtcDatetime
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import POLICY, Permission, require
from stonks.auth.principal import Principal
from stonks.backtest.costs import ExecAlgoAssumption, Trade
from stonks.core.types import Order, Portfolio
from stonks.execution.algos import AlgoParamsError, algo_names, get_algo
from stonks.execution.algos.settings import (
    AlgoSetting,
    clear_setting,
    list_settings,
    resolve_algo,
    set_setting,
)
from stonks.fx import load_fx_rates
from stonks.fx.book import BookFx, book_fx
from stonks.fx.units import instrument_currencies, price_scales
from stonks.logging import get_logger
from stonks.plans.runner import Ticketed
from stonks.portfolio.lots import LotRule, book_lot_rule
from stonks.portfolio.planner import PlanError, RebalancePlan, plan_rebalance
from stonks.production.algo_slices import ParentView, list_parents
from stonks.production.manual import ManualBook
from stonks.production.risk import RiskContext, RiskResult
from stonks.store.bars import prices_relation
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.planner")

Who = Principal | Scope
_TICKER = r"^[A-Za-z0-9._\-^=:]{1,40}$"
_ID = r"^[A-Za-z0-9_.\-]{1,64}$"

#: What the ticket reason names as the trigger.
PLANNER_TRIGGER = "manual"


def _allow(who: Who, permission: Permission) -> None:
    if isinstance(who, Principal):
        require(who, permission)
    elif who.role not in POLICY[permission].roles:
        raise PermissionDenied(f"{permission.value} is not allowed for this user")


def _scope(who: Who) -> Scope:
    return who.scope if isinstance(who, Principal) else who


# ---- models -----------------------------------------------------------------------


class AlgoInfo(BaseModel):
    name: str
    title: str
    description: str
    sliceable: bool = Field(description="Stonks can send it as child orders at other brokers.")
    paper_simulated: bool = Field(
        True, description="IBKR's paper account runs it. VWAP is not run there."
    )
    params_schema: dict[str, Any]
    defaults: dict[str, Any]
    cost_assumption: dict[str, float] = Field(
        description="spread_factor, impact_factor and timing_bps the backtest assumes."
    )


class AlgoList(BaseModel):
    items: list[AlgoInfo]


class AlgoSettingView(BaseModel):
    portfolio_id: str
    strategy_id: str | None = Field(description="Empty: the portfolio's own setting.")
    algo: str
    params: dict[str, Any]
    updated_by: str | None
    updated_at: UtcDatetime


class AlgoSettingList(BaseModel):
    items: list[AlgoSettingView]


class AlgoSettingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    algo: str = Field(min_length=1, max_length=32)
    params: dict[str, Any] = Field(default_factory=dict)
    strategy_id: Annotated[str, Field(pattern=_ID)] | None = None


class SliceView(BaseModel):
    seq: int
    client_id: str
    quantity: float
    send_after: UtcDatetime
    status: Literal["planned", "sent", "skipped"]
    status_reason: str | None
    order_state: str | None
    filled: float


class ParentOrderView(BaseModel):
    """A parent order Stonks works as child slices."""

    client_id: str
    portfolio_id: str
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float
    filled: float
    algo: str
    state: str
    window_start: UtcDatetime
    window_end: UtcDatetime
    slices: list[SliceView]
    unfilled: float = Field(
        default=0.0, description="What it did not fill: still to work, or never once stopped."
    )
    state_reason: str | None = Field(
        default=None,
        description="Why it stopped: a cancel, or 'stopped by halt: ...' (REQ-EXEC-ALGO-10).",
    )


class ParentOrderList(BaseModel):
    items: list[ParentOrderView]


class PlanTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(pattern=_TICKER)
    weight: float = Field(ge=0.0, le=1.0)


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    portfolio_id: str = Field(pattern=_ID)
    source: Literal["strategy", "targets"] = Field(
        description="strategy: the weights of the strategy's test book; targets: your list."
    )
    strategy_id: Annotated[str, Field(pattern=_ID)] | None = None
    targets: list[PlanTarget] = Field(default_factory=list, max_length=500)
    min_trade_value: float = Field(
        default=0.0,
        ge=0.0,
        description="Trades below this value are skipped, in the currency of the plan.",
    )
    short_term_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    long_term_rate: float | None = Field(default=None, ge=0.0, le=1.0)


class PlanConfirm(PlanRequest):
    reason: str = Field(min_length=3, max_length=500)
    key: Annotated[str, Field(pattern=_ID)] | None = Field(
        default=None, description="Idempotency key. Default: one from the plan's trades."
    )


class LotSaleView(BaseModel):
    acquired: date
    quantity: float
    cost_basis: float = Field(description="In the `currency` of the line.")
    proceeds: float = Field(description="In the `currency` of the line.")
    gain: float = Field(description="In the `currency` of the line.")
    holding_period: Literal["short", "long"]


class PlanTaxView(BaseModel):
    lots: list[LotSaleView]
    gain: float = Field(description="In the `currency` of the line.")
    short_term_gain: float = Field(description="In the `currency` of the line.")
    long_term_gain: float = Field(description="In the `currency` of the line.")
    estimated_tax: float | None


class PlanLineView(Priced):
    ticker: str
    price: float | None
    current_quantity: float
    current_weight: float
    target_weight: float
    target_quantity: float
    side: Literal["buy", "sell"] | None
    quantity: float
    value: float
    cost_bps: float | None
    cost: float
    weight_after: float
    skipped: str | None
    tax: PlanTaxView | None


class RebalancePlanView(BaseModel):
    portfolio_id: str
    source: Literal["strategy", "targets"]
    strategy_id: str | None
    as_of: date
    currency: str | None = Field(
        default=None,
        description="The currency of the plan's totals: the portfolio's base currency. Null when a "
        "paper portfolio's plan holds an instrument in another currency, which is not converted.",
    )
    equity: float
    cash_before: float
    cash_after: float
    turnover: float = Field(description="Traded value over the book's value.")
    total_cost: float
    buys: float
    sells: float
    cash_weight_after: float
    max_drift_after: float
    tax_total: float | None
    algo: dict[str, Any] | None = Field(description="The execution algo the trades would use.")
    lines: list[PlanLineView]
    notes: list[str]


class PlanConfirmResult(BaseModel):
    plan: RebalancePlanView
    key: str
    ticket_ids: list[str]
    written: int = Field(description="New tickets. A repeat of the same key writes none.")


# ---- the service ------------------------------------------------------------------


class ExecutionService:
    def __init__(
        self,
        context: AppContext,
        *,
        clock: Callable[[], datetime] | None = None,
        brokers: BrokerOpener | None = None,
    ) -> None:
        self._ctx = context
        self._clock = clock or (lambda: datetime.now(UTC))
        #: Opens a real-broker portfolio's broker (tests pass a fake).
        self._brokers = brokers

    # ---- algos ----------------------------------------------------------------------

    def algos(self, who: Who) -> AlgoList:
        _allow(who, Permission.READ)
        return AlgoList(items=[AlgoInfo(**get_algo(n).describe()) for n in algo_names()])

    def settings(self, who: Who, portfolio_id: str) -> AlgoSettingList:
        _allow(who, Permission.READ)
        with self._ctx.state() as state:
            self._portfolio(state, who, portfolio_id)
            return AlgoSettingList(
                items=[_setting_view(s) for s in list_settings(state, portfolio_id)]
            )

    def set_algo(self, who: Who, portfolio_id: str, body: AlgoSettingUpdate) -> AlgoSettingView:
        """Work the portfolio's orders (or one strategy's) with an algo."""
        _allow(who, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            self._portfolio(state, who, portfolio_id)
            try:
                with state.transaction():
                    before = _algo_values(state, portfolio_id, body.strategy_id)
                    row = set_setting(
                        state,
                        portfolio_id,
                        body.algo,
                        body.params,
                        strategy_id=body.strategy_id,
                        actor=_scope(who).actor,
                        now=self._clock(),
                    )
                    AuditLog(state).record(
                        _scope(who).actor,
                        "execution_algo.set",
                        "portfolio",
                        portfolio_id,
                        portfolio_id=portfolio_id,
                        details={
                            "strategy_id": body.strategy_id,
                            "old": before,
                            "new": {"algo": row.algo, "params": dict(row.params)},
                        },
                    )
            except AlgoParamsError as exc:
                raise ValidationError(str(exc)) from None
            return _setting_view(row)

    def clear_algo(self, who: Who, portfolio_id: str, strategy_id: str | None = None) -> bool:
        """Back to plain orders (or to the portfolio's setting)."""
        _allow(who, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state:
            self._portfolio(state, who, portfolio_id)
            with state.transaction():
                before = _algo_values(state, portfolio_id, strategy_id)
                removed = clear_setting(state, portfolio_id, strategy_id)
                if removed:
                    AuditLog(state).record(
                        _scope(who).actor,
                        "execution_algo.clear",
                        "portfolio",
                        portfolio_id,
                        portfolio_id=portfolio_id,
                        details={"strategy_id": strategy_id, "old": before, "new": None},
                    )
            return removed

    def parents(self, who: Who, portfolio_id: str) -> ParentOrderList:
        """The parent orders Stonks works as child slices, newest first."""
        _allow(who, Permission.READ)
        with self._ctx.state() as state:
            self._portfolio(state, who, portfolio_id)
            return ParentOrderList(
                items=[_parent_view(p) for p in list_parents(state, [portfolio_id])]
            )

    # ---- the planner ------------------------------------------------------------------

    def plan(self, who: Who, body: PlanRequest) -> RebalancePlanView:
        """The trades that reach the targets. Nothing is written or sent."""
        _allow(who, Permission.READ)
        account, book = self._book(who, body.portfolio_id)
        with closing_broker(book.broker):
            return self._plan(body, account, book)[0]

    def confirm(self, who: Who, body: PlanConfirm) -> PlanConfirmResult:
        """One order ticket per trade of the plan, each waiting for approval.
        The trades go through every risk rule of the book first, as a
        tick's and a manual order's do: a rule may shrink or drop a trade,
        and what it did is on the ticket and in the plan's notes."""
        _allow(who, Permission.PORTFOLIO_TRADE)
        from stonks.production.tickets import list_tickets, order_windows, write_tickets

        account, book = self._book(who, body.portfolio_id)
        with closing_broker(book.broker):
            view, plan, (holdings, outside), fx = self._plan(body, account, book)
            trades = plan.trades
            if not trades:
                raise ValidationError("the plan has no trades to confirm")
            key = body.key or _plan_key(account.id, plan)
            now = self._clock()
            orders = [
                Order(
                    client_id=f"plan:{account.id}:{key}:{line.ticker}:{line.side}",
                    ticker=line.ticker,
                    side=line.side,  # type: ignore[arg-type]
                    quantity=line.quantity,
                    order_type="market",
                    portfolio_id=account.id,
                    decision_price=line.price,
                    decided_at=now,
                    decision_context={
                        "trigger": PLANNER_TRIGGER,
                        "source": "planner",
                        "plan_key": key,
                        "planned_from": (
                            body.strategy_id if body.source == "strategy" else "targets"
                        ),
                        "target_weight": line.target_weight,
                        "note": body.reason,
                    },
                    expected_cost_bps=line.cost_bps,
                    position_effect="close" if line.side == "sell" else "open",
                )
                for line in trades
            ]
            # the plan is priced in the book's currency. The rules, the broker
            # and the tickets take the instrument's, and the rules convert it
            # once, as they do for a manual order (REQ-PORT-CON-19)
            orders = [_native(o, fx) for o in orders]
            marks = {
                ln.ticker: _native_price(ln.ticker, ln.price, fx)
                for ln in plan.lines
                if ln.price is not None
            }
            unplanned = sorted(set(outside) - set(marks))
            marks |= self._market(unplanned, plan.as_of)[0]
            with self._ctx.state() as state, self._ctx.lake() as lake:
                risk = self._risk(state, lake, orders, book, holdings, outside, marks, plan.as_of)
                classes = lake.get_asset_classes([o.ticker for o in risk.orders])
        allowed = risk.orders
        adjustments = [a.as_dict() for a in risk.adjustments]
        notes = [
            f"risk: {a['rule']} {a['ticker']} {a['original_quantity']:g} -> "
            f"{a['adjusted_quantity']:g} ({a['reason']})"
            for a in adjustments
        ]
        view = view.model_copy(update={"notes": [*view.notes, *notes]})
        if not allowed:
            raise ConflictError(
                "the risk rules refuse every trade of this plan: " + "; ".join(notes)
            )
        rules = {o.client_id: [a for a in adjustments if a["ticker"] == o.ticker] for o in allowed}
        with self._ctx.state() as state:
            # coins after the 00:00 UTC close, stocks before the open (REQ-LEAD-COIN-3)
            submit = self._ctx.settings.production.live.submit
            window = order_windows(plan.as_of, now, submit, classes)
            written = write_tickets(
                state,
                allowed,
                portfolio_id=account.id,
                tick_id=None,
                as_of=plan.as_of,
                window=window,
                hold=lambda _o: "approve_mode",
                now=now,
                rules=rules,
            )
            AuditLog(state).record(
                _scope(who).actor,
                "planner.confirm",
                "portfolio",
                account.id,
                portfolio_id=account.id,
                details={"key": key, "trades": len(orders), "written": len(written),
                         "risk_adjustments": len(adjustments), "reason": body.reason},
            )  # fmt: skip
            ids = {o.client_id for o in allowed}
            tickets = [
                t for t in list_tickets(state, portfolio_ids=[account.id]) if t.client_id in ids
            ]
        return PlanConfirmResult(
            plan=view, key=key, ticket_ids=sorted(t.id for t in tickets), written=len(written)
        )

    # ---- a plan's buys at the broker (REQ-LEAD-PLAN-3) -----------------------------------

    def plan_lots(self, portfolio_id: str, tickers: list[str]) -> LotRule:
        """The lots the portfolio's broker takes for ``tickers``."""
        _account, book = self._book(Scope.service("plans"), portfolio_id)
        with closing_broker(book.broker):
            return self._lot_rule(book, tickers)

    def plan_instruments(self, portfolio_id: str, tickers: list[str]) -> Mapping[str, Any]:
        """What a plan may do with each of ``tickers`` at the portfolio's
        broker (REQ-LEAD-BUY-8). Empty for a broker that sells only the
        real share and so has nothing to say."""
        from stonks.execution.brokers.base import PlanInstrumentSource

        _account, book = self._book(Scope.service("plans"), portfolio_id)
        with closing_broker(book.broker):
            if not isinstance(book.broker, PlanInstrumentSource):
                return {}
            return book.broker.plan_instruments(tickers)

    def settled_free_cash(self, portfolio_id: str, currency: str) -> float | None:
        """The settled cash the broker reports as free, or ``None`` when it
        cannot be read or is in another currency than ``currency``."""
        from stonks.execution.brokers.base import AccountReader

        try:
            _account, book = self._book(Scope.service("plans"), portfolio_id)
            with closing_broker(book.broker):
                if not isinstance(book.broker, AccountReader):
                    return None
                account = book.broker.fetch_account()
        except Exception as exc:  # no answer counts as no money, never as enough
            _log.warning(
                "planner.cash_unreadable", portfolio_id=portfolio_id, error=type(exc).__name__
            )
            return None
        if account.currency.upper() != currency.upper():
            return None
        return max(0.0, min(account.settled_cash, account.available_funds))

    def plan_limits(
        self,
        portfolio_id: str,
        buys: Mapping[str, float],
        prices: dict[str, float],
        *,
        money: float,
        as_of: date,
        whole_fund: str | None = None,
    ) -> list[Any]:
        """The limits that would cut a plan's buys on a simulated book, with
        the plan's ``money`` already in its cash. Nothing is written."""
        account, book = self._book(Scope.service("plans"), portfolio_id)
        orders = [
            Order(
                client_id=f"preview:{t}",
                ticker=t,
                side="buy",
                quantity=shares,
                portfolio_id=portfolio_id,
                decision_price=prices[t],
                position_effect="open",
            )
            for t, shares in buys.items()
        ]
        with self._ctx.state() as state:
            holdings, outside = self._holdings(state, account, book)
            holdings = replace(holdings, cash=holdings.cash + money)
            unplanned = sorted({*holdings.positions, *outside} - set(prices))
            marks = prices | self._market(unplanned, as_of)[0]
            with self._ctx.lake() as lake:
                risk = self._risk(
                    state,
                    lake,
                    orders,
                    book,
                    holdings,
                    outside,
                    marks,
                    as_of,
                    whole_fund=whole_fund,
                )
        return [a for a in risk.adjustments if a.cuts]

    def rebalance_for_plan(
        self, portfolio_id: str, wanted: Mapping[str, float], *, paper: bool
    ) -> tuple[RebalancePlanView, dict[str, float]]:
        """The planner's trades that bring the plan's tickers to ``wanted``
        (money per ticker) and leave everything else in the portfolio as it
        is, with the whole-portfolio targets that say so. ``paper``: in the
        paper account of a portfolio at a broker."""
        from stonks.app.plan_actions import paper_portfolio_id

        who = Scope.service("plans")
        if paper:
            with self._ctx.state() as state:
                asked = self._portfolio(state, who, portfolio_id)
                portfolio_id = paper_portfolio_id(state, asked, create=False)
        account, book = self._book(who, portfolio_id)
        with closing_broker(book.broker):
            today = self._clock().astimezone(UTC).date()
            with self._ctx.state() as state:
                holdings, _ = self._holdings(state, account, book)
            prices, _ = self._market(sorted(set(wanted) | set(holdings.positions)), today)
            fx = self._book_fx(account, book, prices, today)
            if fx is not None:
                prices = fx.convert_prices(prices)
            worth = {t: q * prices[t] for t, q in holdings.positions.items() if t in prices}
            equity = holdings.cash + sum(worth.values())
            if equity <= 0:
                raise ConflictError("the portfolio has no value to rebalance")
            money = {t: v for t, v in worth.items() if v > 0} | dict(wanted)
            targets = {t: round(v / equity, 8) for t, v in money.items() if v > 0}
            body = PlanRequest(
                portfolio_id=portfolio_id,
                source="targets",
                targets=[PlanTarget(ticker=t, weight=min(w, 1.0)) for t, w in targets.items()],
            )
            view = self._plan(body, account, book)[0]
        return view, targets

    def plan_buys(
        self,
        portfolio_id: str,
        buys: Mapping[str, tuple[str, float]],
        *,
        plan_id: str,
        due: date,
        as_of: date,
        reason: str,
        ask: bool,
        whole_fund: str | None = None,
        costs: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Ticketed]:
        """One order ticket per buy of a regular investing plan, after every
        risk rule of the book. ``buys`` maps a ticker to its client id and
        its shares. ``ask`` holds the tickets for the person's approval,
        else they go out in the next submit window. ``whole_fund`` is the
        broad fund the cap per ticker leaves alone (REQ-PORT-RULE-5) and
        ``costs`` what each ticket shows of its cost (REQ-LEAD-COST-1). A client id that has a
        ticket already keeps it, so a second call orders nothing twice."""
        from stonks.production.tickets import order_windows, write_tickets

        with self._ctx.state() as state:
            out = _written_tickets(state, buys)
        todo = {t: b for t, b in buys.items() if t not in out}
        if not todo:
            return out
        account, book = self._book(Scope.service("plans"), portfolio_id)
        with closing_broker(book.broker):
            now = self._clock()
            with self._ctx.state() as state:
                holdings, outside = self._holdings(state, account, book)
            # every price in the instrument's currency: the rules convert it
            # once, as they do for a manual order (REQ-PORT-CON-19)
            prices, classes = self._market(sorted({*todo, *holdings.positions, *outside}), as_of)
            planned = {t: p for t, p in prices.items() if t in todo or t in holdings.positions}
            self._book_fx(account, book, planned, as_of)  # refuses when a rate is missing
            model = taxed_costs(
                self._ctx, self._ctx.settings.backtest.costs, sorted(todo), as_of
            ).build()
            orders = []
            shown = costs or {}
            for ticker, (client_id, shares) in todo.items():
                price = prices.get(ticker)
                if price is None:
                    out[ticker] = Ticketed(client_id=client_id, reason="there is no price for it")
                    continue
                cost = model.cost(
                    Trade(
                        ticker=ticker,
                        side="buy",
                        quantity=shares,
                        price=price,
                        asset_class=classes.get(ticker, "equity"),  # type: ignore[arg-type]
                    )
                )
                paid = abs(cost.fill_price - price) * shares + cost.fee
                orders.append(
                    Order(
                        client_id=client_id,
                        ticker=ticker,
                        side="buy",
                        quantity=shares,
                        order_type="market",
                        portfolio_id=account.id,
                        decision_price=price,
                        decided_at=now,
                        decision_context={
                            "trigger": PLANNER_TRIGGER,
                            "source": "plan",
                            "plan_id": plan_id,
                            "due_date": due.isoformat(),
                            "note": reason,
                        }
                        | ({"plan_cost": dict(shown[ticker])} if ticker in shown else {}),
                        expected_cost_bps=paid / (price * shares) * 1e4,
                        position_effect="open",
                    )
                )
            if not orders:
                return out
            with self._ctx.state() as state, self._ctx.lake() as lake:
                risk = self._risk(
                    state,
                    lake,
                    orders,
                    book,
                    holdings,
                    outside,
                    prices,
                    as_of,
                    whole_fund=whole_fund,
                )
        adjustments = [a.as_dict() for a in risk.adjustments]
        allowed = risk.orders
        with self._ctx.state() as state:
            write_tickets(
                state,
                allowed,
                portfolio_id=account.id,
                tick_id=None,
                as_of=as_of,
                # each ticker before its own exchange opens (REQ-LEAD-START-5)
                window=order_windows(
                    as_of, now, self._ctx.settings.production.live.submit, classes
                ),
                hold=lambda _o: "approve_mode" if ask else None,
                now=now,
                rules={
                    o.client_id: [a for a in adjustments if a["ticker"] == o.ticker]
                    for o in allowed
                },
            )
            written = _written_tickets(state, todo)
        for order in orders:
            # a note that leaves the shares alone (the price limit) is no reason
            why = ", ".join(
                a.reason for a in risk.adjustments if a.ticker == order.ticker and a.cuts
            )
            made = written.get(order.ticker)
            out[order.ticker] = (
                Ticketed(client_id=order.client_id, reason=why or "a risk rule refused it")
                if made is None
                else replace(made, reason=why or None)
            )
        return out

    def _book(self, who: Who, portfolio_id: str) -> tuple[AccountPortfolio, ManualBook]:
        """The portfolio and the book its orders trade in: the tick's risk
        policy and broker (the same book manual orders use)."""
        from stonks.app.manual_orders import ManualOrdersService

        with self._ctx.state() as state:
            account = self._portfolio(state, who, portfolio_id)
            book = ManualOrdersService(self._ctx, brokers=self._brokers).book(state, account)
        return account, book

    def _holdings(
        self, state: SqliteState, account: AccountPortfolio, book: ManualBook
    ) -> tuple[Portfolio, dict[str, float]]:
        """What the plan sizes from, as the tick sees the book, and the
        positions of the account the book does not own: the Stonks
        ledger for a simulated book. At a real broker it is the broker's
        account, narrowed to the positions the book owns (a linked
        connection) or without the owner's manual holdings (the default
        portfolio at an external broker)."""
        from stonks.production.corporate_actions import load_corporate_actions
        from stonks.production.ownership import (
            managed_view,
            manual_positions,
            owned_positions,
            strip_holdings,
        )
        from stonks.production.prices import held_tickers
        from stonks.production.tick import _load_or_seed_portfolio

        if book.broker is None:
            return _load_or_seed_portfolio(state, book.initial_cash, account.id), {}
        whole = book.broker.fetch_portfolio()
        day = self._clock().astimezone(UTC).date()
        with self._ctx.lake() as lake:
            actions = load_corporate_actions(lake, held_tickers(dict(whole.positions)))
        if account.kind == "broker":
            return managed_view(whole, owned_positions(state, account.id, actions, on=day))
        return strip_holdings(whole, manual_positions(state, account.id, actions, on=day))

    def _risk(
        self,
        state: SqliteState,
        lake: Any,
        orders: list[Order],
        book: ManualBook,
        holdings: Portfolio,
        outside: dict[str, float],
        prices: dict[str, float],
        as_of: date,
        *,
        whole_fund: str | None = None,
    ) -> RiskResult:
        """Every risk rule of the book over the planned orders (the account
        rules and the live safeguards too, at a real broker). ``prices`` are
        in each instrument's currency, ``outside`` is what the account holds
        and the book does not own."""
        from stonks.production.manual import apply_book_risk, book_risk_context
        from stonks.production.prices import held_tickers, load_prices
        from stonks.production.settings_builder import build_tick_settings
        from stonks.production.tick import _asset_classes

        tick = build_tick_settings(self._ctx.settings, [])
        tickers = sorted({o.ticker for o in orders})
        tick = tick.with_market_taxes(lake, tickers, as_of)
        every = sorted({*tickers, *held_tickers(dict(holdings.positions))})
        # the rules see the book at the closes the plan was sized at, and
        # the volume of each close's bar (the liquidity and impact inputs)
        volumes = load_prices(
            lake, [], every, as_of, max_staleness_days=tick.max_price_staleness_days
        ).volumes
        classes = _asset_classes(lake, every)
        context = book_risk_context(
            state,
            lake,
            book,
            tick,
            holdings,
            prices,
            classes,
            as_of,
            universe=tickers,
            volumes=volumes,
            outside=outside,
        )
        if whole_fund is not None:
            context = replace(
                context
                or RiskContext(
                    portfolio=holdings,
                    prices=prices,
                    asset_classes=classes,
                    policy=book.risk,
                    portfolio_id=book.portfolio_id,
                    as_of=as_of,
                    allow_short=book.allow_short,
                ),
                whole_fund=whole_fund,
            )
        return apply_book_risk(orders, book, tick, holdings, prices, classes, volumes, context)

    def _plan(
        self, body: PlanRequest, account: AccountPortfolio, book: ManualBook
    ) -> tuple[RebalancePlanView, RebalancePlan, tuple[Portfolio, dict[str, float]], BookFx | None]:
        today = self._clock().astimezone(UTC).date()
        with self._ctx.state() as state:
            targets = self._targets(state, body)
            holdings, outside = self._holdings(state, account, book)
            algo = resolve_algo(state, account.id, body.strategy_id)
        tickers = sorted(set(targets) | set(holdings.positions))
        prices, classes = self._market(tickers, today)
        fx = self._book_fx(account, book, prices, today)
        if fx is not None:
            prices = fx.convert_prices(prices)
        lot_rule = self._lot_rule(book, tickers)
        lots = None
        if any(q > 0 for q in holdings.positions.values()):
            from stonks.app.tax import TaxService

            try:
                opened = TaxService(self._ctx).open_lots(account.id, today)
            except ValidationError:
                opened = None  # a missing FX rate leaves the preview out
            if opened is not None:
                lots = {}
                for lot in opened:
                    lots.setdefault(lot.ticker, []).append(lot)
                # shares of unknown cost (a holdings export) have no gain to show
                unknown = {lot.ticker for lot in opened if not lot.cost_known}
                lots = {t: held for t, held in lots.items() if t not in unknown}
        rates = None
        if body.short_term_rate is not None or body.long_term_rate is not None:
            rates = {"short": body.short_term_rate or 0.0, "long": body.long_term_rate or 0.0}
        costs = self._ctx.settings.backtest.costs
        if algo is not None:
            costs = costs.model_copy(update={"exec_algo": ExecAlgoAssumption(**algo)})
        try:
            plan = plan_rebalance(
                as_of=today,
                cash=holdings.cash,
                positions=dict(holdings.positions),
                prices=prices,
                targets=targets,
                cost_model=taxed_costs(self._ctx, costs, tickers, today).build(),
                asset_classes=classes,  # type: ignore[arg-type]
                min_trade_value=body.min_trade_value,
                lots=lots,
                tax_rates=rates,  # type: ignore[arg-type]
                lot_rule=lot_rule,
            )
        except PlanError as exc:
            raise ValidationError(str(exc)) from None
        view = _plan_view(plan, body, algo)
        price_views(self._ctx, view.lines, portfolio_id=account.id)
        if fx is not None:
            for line in view.lines:
                line.currency = fx.currency  # the plan priced it in the book's
        base = (account.base_currency or "").upper() or None
        if fx is not None or shared_currency(self._ctx, tickers, default=base) == base:
            view.currency = base
        return view, plan, (holdings, outside), fx

    def _lot_rule(self, book: ManualBook, tickers: list[str]) -> LotRule:
        """The book's lot rule, as its tick and its manual orders size: its
        broker's profile and per-instrument answers at a real broker, else
        ``[backtest.lots]`` (REQ-EXEC-ALGO-7)."""
        from stonks.production.settings_builder import build_tick_settings

        external = book.broker is not None
        rule = build_tick_settings(self._ctx.settings, []).lot_rule(external=external)
        if external and tickers:
            rule = book_lot_rule(rule, book.broker, tickers)
        return rule

    def _book_fx(
        self, account: AccountPortfolio, book: ManualBook, prices: dict[str, float], day: date
    ) -> BookFx | None:
        """The rates that put ``prices`` in the book's currency, as the tick
        sizes a book at a real broker (REQ-PORT-CON-19, P12: rates known on
        ``day``). ``None`` for a simulated book (its ledger settles in each
        instrument's currency) or when every ticker is in the book's
        currency. A ticker with no rate refuses the plan: it cannot be sized."""
        target = (account.base_currency or "").upper()
        if book.broker is None or not target or not prices:
            return None
        try:
            with self._ctx.lake() as lake:
                currencies = instrument_currencies(lake, list(prices))
                foreign = {c for c in currencies.values() if c != target}
                if not foreign:
                    return None
                rates = load_fx_rates(lake, {*foreign, target}, end=day)
        except Exception as exc:  # an unreadable lake refuses, never sizes at par
            raise ValidationError(
                f"the FX rates into {target} could not be read, so the plan cannot be sized"
            ) from exc
        fx = book_fx(currencies, prices, target, rates, day)
        if fx is not None and fx.missing:
            reasons = "; ".join(f"{t}: {fx.reason(t)}" for t in sorted(fx.missing))
            raise ValidationError(f"the plan cannot be sized in {target}: {reasons}")
        return fx

    def _targets(self, state: SqliteState, body: PlanRequest) -> dict[str, float]:
        if body.source == "targets":
            if body.strategy_id is not None:
                raise ValidationError("a target list takes no strategy_id")
            out: dict[str, float] = {}
            for t in body.targets:
                if t.ticker in out:
                    raise ValidationError(f"{t.ticker} is listed twice")
                out[t.ticker] = t.weight
            return out
        if body.strategy_id is None:
            raise ValidationError("name the strategy (strategy_id)")
        if body.targets:
            raise ValidationError("a strategy plan takes no target list")
        if not state.sql("SELECT 1 FROM strategies WHERE id = ?", [body.strategy_id]):
            raise NotFoundError(f"strategy {body.strategy_id!r} not found")
        rows = state.sql(
            "SELECT ticker, model_weight FROM signals WHERE strategy_id = ? AND as_of ="
            " (SELECT MAX(as_of) FROM signals WHERE strategy_id = ? AND model_weight IS NOT NULL)"
            " AND model_weight IS NOT NULL",
            [body.strategy_id, body.strategy_id],
        )
        if not rows:
            raise ValidationError(f"strategy {body.strategy_id} has no test book weights yet")
        return {r["ticker"]: max(0.0, float(r["model_weight"])) for r in rows}

    def _market(self, tickers: list[str], day: date) -> tuple[dict[str, float], dict[str, str]]:
        if not tickers:
            return {}, {}
        with self._ctx.lake() as lake:
            df = lake.sql(
                f"SELECT ticker, arg_max(close, date) AS close FROM {prices_relation(lake, tickers)}"
                " WHERE ticker = ANY(?) AND date <= ? AND close IS NOT NULL GROUP BY ticker",
                [tickers, day],
            )
            classes = lake.get_asset_classes(tickers)
            scales = price_scales(lake, tickers)  # pence to pounds, as the tick prices
        prices = {
            str(r["ticker"]): float(r["close"]) * scales.get(str(r["ticker"]), 1.0)
            for r in df.to_dict("records")
        }
        return prices, dict(classes)

    @staticmethod
    def _portfolio(state: SqliteState, who: Who, portfolio_id: str) -> AccountPortfolio:
        try:
            return owned_portfolio(state, _scope(who), portfolio_id)
        except NotFound as exc:
            raise NotFoundError(str(exc)) from None


def _written_tickets(
    state: SqliteState, buys: Mapping[str, tuple[str, float]]
) -> dict[str, Ticketed]:
    """The tickets that exist for a plan's buys, per ticker."""
    marks = ",".join("?" for _ in buys)
    rows = state.sql(
        f"SELECT id, client_id, ticker, quantity FROM order_tickets WHERE client_id IN ({marks})",
        [client_id for client_id, _ in buys.values()],
    )
    return {r["ticker"]: Ticketed(float(r["quantity"]), r["id"], r["client_id"]) for r in rows}


def _native(order: Order, fx: BookFx | None) -> Order:
    """``order`` priced in its instrument's currency again."""
    if order.decision_price is None:
        return order
    return replace(order, decision_price=_native_price(order.ticker, order.decision_price, fx))


def _native_price(ticker: str, price: float, fx: BookFx | None) -> float:
    """A price in the book's currency, in ``ticker``'s own again."""
    rate = fx.rate(ticker) if fx is not None else None
    return price if rate is None or rate == 1.0 else price / rate


def _plan_key(portfolio_id: str, plan: RebalancePlan) -> str:
    """A key from the plan's day and trades, so confirming the same plan
    twice writes its tickets once."""
    content = json.dumps(
        [portfolio_id, plan.as_of.isoformat(),
         [(t.ticker, t.side, t.quantity) for t in plan.trades]],
    )  # fmt: skip
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]


def _algo_values(
    state: SqliteState, portfolio_id: str, strategy_id: str | None
) -> dict[str, Any] | None:
    """The stored algo of the portfolio (or of one strategy in it), for the
    audit row's old value."""
    for s in list_settings(state, portfolio_id):
        if s.strategy_id == strategy_id:
            return {"algo": s.algo, "params": dict(s.params)}
    return None


def _setting_view(s: AlgoSetting) -> AlgoSettingView:
    return AlgoSettingView(
        portfolio_id=s.portfolio_id,
        strategy_id=s.strategy_id,
        algo=s.algo,
        params=dict(s.params),
        updated_by=s.updated_by,
        updated_at=s.updated_at,
    )


def _parent_view(p: ParentView) -> ParentOrderView:
    return ParentOrderView(
        client_id=p.client_id,
        portfolio_id=p.portfolio_id,
        ticker=p.ticker,
        side=p.side,  # type: ignore[arg-type]
        quantity=p.quantity,
        filled=p.filled,
        algo=p.algo,
        state=p.state,
        window_start=p.window_start,
        window_end=p.window_end,
        slices=[SliceView(**s) for s in p.slices],
        unfilled=p.unfilled,
        state_reason=p.state_reason,
    )


def _plan_view(
    plan: RebalancePlan, body: PlanRequest, algo: dict[str, Any] | None
) -> RebalancePlanView:
    lines = []
    for line in plan.lines:
        tax = None
        if line.tax is not None:
            tax = PlanTaxView(
                lots=[LotSaleView(**s.__dict__) for s in line.tax.lots],
                gain=line.tax.gain,
                short_term_gain=line.tax.short_term_gain,
                long_term_gain=line.tax.long_term_gain,
                estimated_tax=line.tax.estimated_tax,
            )
        data = {k: v for k, v in line.__dict__.items() if k != "tax"}
        lines.append(PlanLineView(**data, tax=tax))
    return RebalancePlanView(
        portfolio_id=body.portfolio_id,
        source=body.source,
        strategy_id=body.strategy_id,
        as_of=plan.as_of,
        equity=plan.equity,
        cash_before=plan.cash_before,
        cash_after=plan.cash_after,
        turnover=plan.turnover,
        total_cost=plan.total_cost,
        buys=plan.buys,
        sells=plan.sells,
        cash_weight_after=plan.cash_weight_after,
        max_drift_after=plan.max_drift_after,
        tax_total=plan.tax_total,
        algo=algo,
        lines=lines,
        notes=list(plan.notes),
    )
