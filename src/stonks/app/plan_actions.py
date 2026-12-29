"""What working a plan's date does in the rest of Stonks: the real
:class:`~stonks.plans.runner.PlanActions` (REQ-LEAD-PLAN-3, -11, -12).

- **On paper** the deposit goes through
  :class:`~stonks.app.cash_flows.CashFlowService` and each buy through
  :class:`~stonks.app.manual_orders.ManualOrdersService` with a client id
  fixed by the plan, the date and the ticker. The book is the plan's
  simulated portfolio, or the paper account beside a portfolio at a broker.
- **At the broker** Stonks moves no money. The buys become order tickets
  (:meth:`~stonks.app.planner.ExecutionService.plan_buys`), which pass
  every risk rule and the live safeguards and are sent by the submit job in
  its window. Ask me first holds them for the person's approval, with the
  same fresh second factor any ticket asks for.

Every order passes the same risk rules as any other order. Money is given
back in the plan's currency, at the rate of the day.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

from stonks.accounts import NotFound, Role, Scope, owned_portfolio
from stonks.accounts import Portfolio as AccountPortfolio
from stonks.app.context import AppContext
from stonks.app.drain_gates import OrderHeld
from stonks.app.errors import BusyError, LakeUnavailableError
from stonks.app.order_costs import taxed_costs
from stonks.backtest.costs import CostModel, FixedCostModel
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.corporate_actions import Split
from stonks.logging import get_logger
from stonks.notify.events import Event
from stonks.plans.books import AT_BROKER, PlanBook, plan_book, stage_sends
from stonks.plans.runner import (
    Fill,
    PlanRow,
    PlanStopped,
    PlanWaits,
    Ticketed,
    plan_client_key,
)
from stonks.plans.sizing import BuyRules
from stonks.plans.stops import TickerStop
from stonks.portfolio.lots import LotSettings
from stonks.scheduling.calendar import (
    MarketCalendar,
    UnknownCalendarError,
    calendar_for_ticker,
    get_calendar,
)
from stonks.store.state import SqliteState

__all__ = ["SUSPENDED_SESSIONS", "AppPlanActions", "paper_portfolio_id", "trades_at_broker"]

_log = get_logger("stonks.app.plan_actions")

#: Prices are read however old: each line shows the date of its price.
_ANY_AGE_DAYS = 36_500
#: A ticker with no price for more than this many sessions, while its
#: exchange kept trading, counts as suspended.
SUSPENDED_SESSIONS = 5


def paper_portfolio_id(state: SqliteState, account: AccountPortfolio, *, create: bool) -> str:
    """The book a plan buys on paper: the simulated portfolio itself, or the
    paper account beside a portfolio at a broker."""
    from stonks.accounts.paper import ensure_paper_account

    if account.kind != "broker":
        return account.id
    return ensure_paper_account(state, account, create=create).id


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


class AppPlanActions:
    def __init__(
        self,
        context: AppContext,
        state: SqliteState,
        publish: Callable[[Event], Any],
        services: Any | None = None,
        *,
        day: date | None = None,
    ) -> None:
        self._ctx = context
        self._state = state
        self._publish = publish
        self._services = services
        #: The day whose market taxes a buy is priced with.
        self._day = day or SYSTEM_CLOCK.now().date()

    # ---- prices and rules --------------------------------------------------------------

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

    def rules(self, plan: PlanRow, book: PlanBook, tickers: Sequence[str]) -> BuyRules:
        """Whole shares and the paper costs on paper, the broker's own lots
        and the costs the planner estimates with at a broker. A list for
        your own broker names whole shares and knows no fee."""
        with self._ctx.lake() as lake:
            classes = dict(lake.get_asset_classes(list(tickers)))
        lots = LotSettings().rule("whole_shares")
        if book == "own":
            return BuyRules(lots=lots, asset_classes=classes)
        if book in AT_BROKER:
            if self._services is not None:
                lots = self._services.execution.plan_lots(plan.portfolio_id, list(tickers))
            costs = taxed_costs(self._ctx, self._ctx.settings.backtest.costs, tickers, self._day)
            return BuyRules(lots=lots, cost_model=costs.build(), asset_classes=classes)
        return BuyRules(lots=lots, cost_model=self._paper_costs(tickers), asset_classes=classes)

    def _paper_costs(self, tickers: Sequence[str]) -> CostModel:
        """What a paper fill costs, so a date never plans to spend more
        than its money."""
        from stonks.execution.brokers.simulated import SimulatedCosts

        costs = SimulatedCosts.from_settings(self._ctx.settings)
        if costs.model is not None:
            return taxed_costs(self._ctx, costs.model, tickers, self._day).build()
        return FixedCostModel(slippage_bps=costs.slippage_bps, fee_per_trade=costs.fee_per_trade)

    # ---- tickers that stop, and splits ---------------------------------------------------

    def statuses(self, plan: PlanRow, day: date) -> Mapping[str, TickerStop]:
        """Delisted, merged, suspended, or not for this account any more."""
        from stonks.app.buyable import blocked_tickers

        tickers = plan.terms.tickers
        real = plan_book(self._state, plan.portfolio_id, plan.terms) != "paper"
        with self._ctx.lake() as lake:
            found = self._gone(lake, tickers, day)
            left = [t for t in tickers if t not in found]
            found |= self._suspended(lake, left, day)
            blocked = (
                blocked_tickers(self._state, lake, plan.portfolio_id, left, day) if real else None
            )
        for b in blocked or []:
            found.setdefault(b.ticker, TickerStop(b.ticker, "not_buyable", b.reason))
        return found

    @staticmethod
    def _gone(lake: Any, tickers: Sequence[str], day: date) -> dict[str, TickerStop]:
        df = lake.sql(
            "SELECT id, delisted_date, delisting_reason FROM instruments WHERE id = ANY(?)"
            " AND (COALESCE(is_delisted, FALSE) OR delisted_date <= ?)",
            [list(tickers), day],
        )
        out: dict[str, TickerStop] = {}
        for row in df.to_dict("records"):
            when = row["delisted_date"]
            on = f" on {str(when)[:10]}" if when is not None and when == when else ""
            merged = str(row["delisting_reason"] or "").lower() == "merger"
            out[str(row["id"])] = TickerStop(
                str(row["id"]),
                "merged" if merged else "delisted",
                f"it merged into another company{on}"
                if merged
                else f"it was taken off its exchange{on}",
            )
        return out

    def _suspended(self, lake: Any, tickers: Sequence[str], day: date) -> dict[str, TickerStop]:
        """Tickers with no price for more than five sessions while other
        tickers of their exchange have one. A late ingest stops the whole
        exchange's prices, so it never reads as a suspension."""
        if not tickers:
            return {}
        last = _last_bars(lake, tickers, day)
        out: dict[str, TickerStop] = {}
        for ticker in tickers:
            seen = last.get(ticker)
            if seen is None:
                continue  # never priced here: the line says there is no price
            exchange = _exchange_last_bar(lake, ticker, day)
            if exchange is None or exchange <= seen:
                continue
            calendar = self.calendar(ticker)
            if len(calendar.sessions(seen + timedelta(days=1), exchange)) > SUSPENDED_SESSIONS:
                out[ticker] = TickerStop(
                    ticker, "suspended", f"it has had no price since {seen.isoformat()}"
                )
        return out

    def splits(self, tickers: Sequence[str], since: date, until: date) -> Sequence[Split]:
        from stonks.store.corporate_actions import LakeCorporateActions

        with self._ctx.lake() as lake:
            events = LakeCorporateActions(lake).load(list(tickers))
        return [
            e
            for t in tickers
            for e in events.for_ticker(t)
            if isinstance(e, Split) and since < e.ex_date <= until
        ]

    # ---- on paper ----------------------------------------------------------------------

    def _account(self, plan: PlanRow) -> AccountPortfolio:
        return owned_portfolio(self._state, Scope.service("plans"), plan.portfolio_id)

    def _paper_book(self, plan: PlanRow) -> tuple[AccountPortfolio, str]:
        """The plan's portfolio and the simulated book it buys on. Checked
        again on every date: a portfolio can move to real money after its
        plan was made, and a plan on paper never follows it."""
        account = self._account(plan)
        if account.kind != "broker" and trades_at_broker(
            self._ctx, self._state, account.id, account.kind
        ):
            raise PlanStopped("the plan's portfolio is no longer simulated")
        return account, paper_portfolio_id(self._state, account, create=True)

    def deposit(self, plan: PlanRow, due: date, amount: float, day: date) -> int:
        """The date's deposit, made by the plan for its owner through
        :meth:`~stonks.app.cash_flows.CashFlowService.record_for_plan`,
        which writes it at most once per plan and date (REQ-LEAD-CASH-2).
        A trading run that is still working leaves the date for the next run."""
        from stonks.app.cash_flows import CashFlowService

        users = self._state.sql("SELECT role FROM users WHERE id = ?", [plan.owner_id])
        if not users:
            raise LookupError(f"the owner of plan {plan.id} is gone")
        account, book = self._paper_book(plan)
        # a paper account is not one a person opens, so the plan's service does
        who = (
            Scope(user_id=plan.owner_id, role=Role(users[0]["role"]))
            if book == account.id
            else Scope.service("plans")
        )
        done = CashFlowService(self._ctx).record_for_plan(
            who,
            book,
            plan_id=plan.id,
            due=due,
            amount=amount,
            currency=plan.terms.currency,
            flow_date=day,
        )
        if done.flow is None:
            raise PlanWaits("a trading run is working. The date is worked at the next run")
        return int(done.flow.id or 0)

    def buy(self, plan: PlanRow, due: date, ticker: str, shares: float, day: date) -> Fill:
        """The buy goes through the manual order path with every rule and
        halt. A large manual order asks the person to type its amount back
        (REQ-PORT-PRE-14). The person set this one when they saved the plan,
        and it is never for more than the date's list, so the plan confirms
        it. A limit that leaves room for less buys less, and the rest of the
        money is carried."""
        from stonks.app.manual_orders import LargeOrderUnconfirmedError, ManualOrderRequest

        if self._services is None:
            raise RuntimeError("buying needs the app's order service")
        _, book = self._paper_book(plan)
        if self._state.sql("SELECT 1 FROM tick_runs WHERE status = 'running' LIMIT 1"):
            raise PlanWaits("a trading run is working. The date is worked at the next run")
        place, who = self._services.manual_orders.place, Scope.service("plans")
        order = ManualOrderRequest(
            portfolio_id=book,
            ticker=ticker,
            side="buy",
            quantity=shares,
            reason=f"Regular investing: {plan.label}, date {due.isoformat()}",
            client_id=plan_client_key(plan.id, due, ticker),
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
            found = self._fills(plan, result.client_id, ticker, day)
            if found is not None:
                return found
        return Fill("refused", result.client_id, reason=result.reason or result.status)

    def _fills(self, plan: PlanRow, client_id: str, ticker: str, day: date) -> Fill | None:
        """What the order (or its child slices) filled, in the plan's
        currency."""
        ids = [client_id]
        if self._state.sql(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'algo_slices'"
        ):
            ids += [
                r["child_client_id"]
                for r in self._state.sql(
                    "SELECT child_client_id FROM algo_slices WHERE parent_client_id = ?",
                    [client_id],
                )
            ]
        marks = ",".join("?" for _ in ids)
        rows = self._state.sql(
            "SELECT quantity, price, fee, fee_currency, filled_at FROM fills"
            f" WHERE order_client_id IN ({marks}) ORDER BY filled_at",
            ids,
        )
        shares = sum(float(r["quantity"]) for r in rows)
        if shares <= 0:
            return None
        rate = self._to_plan(plan, ticker, day)
        paid = sum(float(r["quantity"]) * float(r["price"]) for r in rows) / shares
        unit = rate(None)
        fees = sum(float(r["fee"] or 0.0) * (rate(r["fee_currency"]) or 1.0) for r in rows)
        filled_on = datetime.fromisoformat(rows[-1]["filled_at"])
        return Fill(
            "filled",
            client_id,
            shares,
            paid * unit if unit is not None else None,
            fee=round(fees, 6),
            day=filled_on.date(),
        )

    def _to_plan(
        self, plan: PlanRow, ticker: str, day: date
    ) -> Callable[[str | None], float | None]:
        """The rate from a currency (``None``: the ticker's own) into the
        plan's, or ``None`` when there is none now. The order is out by then,
        so a lake that cannot be read is no reason to fail."""
        from stonks.fx import load_fx_rates
        from stonks.fx.units import instrument_currencies

        target = plan.terms.currency
        own, rates = None, None
        try:
            with self._ctx.lake() as lake:
                own = instrument_currencies(lake, [ticker]).get(ticker, target)
                rates = load_fx_rates(lake, {own, target, "USD"}, end=day)
        except Exception as exc:
            _log.warning("plans.fill_price.no_rate", ticker=ticker, error=type(exc).__name__)

        def rate(currency: str | None) -> float | None:
            code = currency or own
            if code == target:
                return 1.0
            return rates.rate(code, target, day) if rates is not None and code else None

        return rate

    # ---- at the broker -----------------------------------------------------------------

    def broker_blockers(self, plan: PlanRow) -> Sequence[str]:
        from stonks.accounts.real_money import real_money_blockers
        from stonks.accounts.subscriptions import connection_blockers

        try:
            account = self._account(plan)
        except NotFound:
            return ["the portfolio is gone"]
        if account.status != "active":
            return [f"the portfolio is {account.status}"]
        if account.kind != "broker":
            return ["the portfolio is not at a broker"]
        reasons: list[str] = []
        if not stage_sends(self._state, account.id):
            reasons.append("the portfolio's live stage sends no orders")
        reasons += connection_blockers(self._state, account)
        reasons += real_money_blockers(self._state, plan.owner_id)
        return reasons

    def free_cash(self, plan: PlanRow) -> float | None:
        if self._services is None:
            return None
        return self._services.execution.settled_free_cash(plan.portfolio_id, plan.terms.currency)

    def tickets(
        self, plan: PlanRow, due: date, buys: Mapping[str, float], day: date, *, ask: bool
    ) -> Mapping[str, Ticketed]:
        if self._services is None:
            raise RuntimeError("buying needs the app's order service")
        return self._services.execution.plan_buys(
            plan.portfolio_id,
            {t: (plan_client_key(plan.id, due, t), shares) for t, shares in buys.items()},
            plan_id=plan.id,
            due=due,
            as_of=day,
            reason=f"Regular investing: {plan.label}, date {due.isoformat()}",
            ask=ask,
        )

    def outcome(self, plan: PlanRow, ticket_id: str) -> Fill | None:
        from stonks.production.tickets import get_ticket

        ticket = get_ticket(self._state, ticket_id)
        if ticket.status in ("awaiting_approval", "approved", "submitted"):
            return None
        # An order that ended early may have bought some shares first.
        found = self._fills(plan, ticket.client_id, ticket.ticker, SYSTEM_CLOCK.now().date())
        if found is None:
            return Fill("refused", ticket.client_id, reason=_why(ticket))
        return found if ticket.status == "filled" else replace(found, reason=_why(ticket))

    def halted(self, plan: PlanRow, day: date) -> bool:
        from stonks.production.halts import active_halts

        account = self._account(plan)
        book = paper_portfolio_id(self._state, account, create=False)
        return any(
            h.halt == "all"
            for pid in {account.id, book}
            for h in active_halts(self._state, day, portfolio_id=pid, user_id=plan.owner_id)
        )

    # ---- the rest ----------------------------------------------------------------------

    def publish(self, event: Event) -> None:
        self._publish(event)

    def calendar(self, ticker: str | None) -> MarketCalendar:
        if ticker is not None:
            try:
                return calendar_for_ticker(ticker)
            except (UnknownCalendarError, ValueError):
                pass
        return get_calendar("XNYS")


def _why(ticket: Any) -> str:
    """Why a ticket bought nothing, in plain words."""
    said = ticket.status_reason or ticket.decision_reason
    plain = {
        "rejected": "you said no to the order",
        "expired": "the order was not approved in time"
        if ticket.hold and ticket.decided_at is None
        else "the order was not sent in time",
        "unfilled": "the order did not fill",
        "cancelled": "the order was cancelled",
        "failed": "the broker refused the order",
    }.get(ticket.status, f"the order ended as {ticket.status}")
    return f"{plain} ({said})" if said else plain


def _last_bars(lake: Any, tickers: Sequence[str], day: date) -> dict[str, date]:
    from stonks.store.bars import prices_relation

    df = lake.sql(
        f"SELECT ticker, MAX(date) AS d FROM {prices_relation(lake, list(tickers))}"
        " WHERE ticker = ANY(?) AND date <= ? GROUP BY ticker",
        [list(tickers), day],
    )
    return {str(r["ticker"]): _as_date(r["d"]) for r in df.to_dict("records")}


def _exchange_last_bar(lake: Any, ticker: str, day: date) -> date | None:
    """The newest daily bar of any ticker on the same exchange."""
    if "." not in ticker:
        return None
    like = f"%.{ticker.rsplit('.', 1)[1]}"
    if lake.bar_series_ready():  # one row per series, never the bars themselves
        sql = "SELECT MAX(last_bar) AS d FROM bar_series WHERE interval = '1d' AND ticker LIKE ?"
        df = lake.sql(sql, [like])
    elif lake.bar_backend == "parquet":
        return None  # the index is not built: never scan every file for this
    else:
        df = lake.sql("SELECT MAX(date) AS d FROM prices WHERE ticker LIKE ?", [like])
    value = df["d"].iloc[0] if len(df) else None
    if value is None or value != value:
        return None
    return min(_as_date(value), day)


def _as_date(value: Any) -> date:
    return date.fromisoformat(str(value)[:10])
