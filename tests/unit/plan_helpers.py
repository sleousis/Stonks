"""A fake portfolio, broker and channel for the plan tests: deposits,
orders and tickets are kept once per key, as the app keeps them."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from stonks.core.corporate_actions import Split
from stonks.notify.events import Event
from stonks.plans.books import PlanBook
from stonks.plans.runner import (
    BrokerTrade,
    Fill,
    PlannedCost,
    PlanRow,
    PlanWaits,
    Ticketed,
    plan_client_key,
)
from stonks.plans.sizing import BuyRules
from stonks.plans.stops import TickerStop
from stonks.plans.store import create_plan
from stonks.plans.terms import PlanTerms
from stonks.scheduling.calendar import MarketCalendar, calendar_for_ticker, get_calendar


class Stop(BaseException):
    """The process stops here (not an Exception: nothing may catch it)."""


@dataclass
class FakeBook:
    quotes: dict[str, float]
    deposits: dict[tuple[str, date], int] = field(default_factory=dict)
    amounts: dict[tuple[str, date], float] = field(default_factory=dict)
    orders: dict[str, tuple[str, float]] = field(default_factory=dict)
    deposit_calls: int = 0
    events: list[Event] = field(default_factory=list)
    refuse: set[str] = field(default_factory=set)
    #: ``deposit`` or a ticker that only has to wait (a trading run works)
    wait: set[str] = field(default_factory=set)
    fee: float = 0.0
    stopped: dict[str, TickerStop] = field(default_factory=dict)
    split_events: list[Split] = field(default_factory=list)
    buy_rules: BuyRules = field(default_factory=BuyRules)
    blockers: list[str] = field(default_factory=list)
    cash: float | None = 1e9
    asked: dict[str, bool] = field(default_factory=dict)
    outcomes: dict[str, Fill] = field(default_factory=dict)
    halt: bool = False
    login: bool = True
    #: The day the quotes are from (``None``: the day asked for).
    quote_day: date | None = None
    cost: PlannedCost | None = None
    conversions: dict[date, float] = field(default_factory=dict)
    trades: list[BrokerTrade] = field(default_factory=list)

    # PlanActions
    def login_ok(self, plan: PlanRow) -> bool:
        return self.login

    def planned_cost(
        self, plan: PlanRow, book: PlanBook, buys: Mapping[str, tuple[float, float]], day: date
    ) -> PlannedCost | None:
        return self.cost

    def conversion_cost(self, plan: PlanRow, due: date) -> float | None:
        return self.conversions.get(due)

    def broker_trades(self, plan: PlanRow, since: date, until: date) -> Sequence[BrokerTrade]:
        return [t for t in self.trades if since <= t.day <= until]

    def prices(
        self, tickers: Sequence[str], day: date, currency: str
    ) -> Mapping[str, tuple[float, date]]:
        return {t: (self.quotes[t], self.quote_day or day) for t in tickers if t in self.quotes}

    def rules(self, plan: PlanRow, book: PlanBook, tickers: Sequence[str]) -> BuyRules:
        return self.buy_rules

    def statuses(self, plan: PlanRow, day: date) -> Mapping[str, TickerStop]:
        return self.stopped

    def splits(self, tickers: Sequence[str], since: date, until: date) -> Sequence[Split]:
        return [s for s in self.split_events if s.ticker in tickers and since < s.ex_date <= until]

    def deposit(self, plan: PlanRow, due: date, amount: float, day: date) -> int:
        self.deposit_calls += 1
        if "deposit" in self.wait:
            raise PlanWaits("a trading run is working")
        key = (plan.id, due)
        if key not in self.deposits:  # the app finds its own earlier deposit
            self.deposits[key] = len(self.deposits) + 1
            self.amounts[key] = amount
        return self.deposits[key]

    def buy(self, plan: PlanRow, due: date, ticker: str, shares: float, day: date) -> Fill:
        key = plan_client_key(plan.id, due, ticker)
        if ticker in self.refuse:
            raise RuntimeError("a risk rule refused it")
        if ticker in self.wait:
            raise PlanWaits("a trading run is working")
        self.orders.setdefault(key, (ticker, shares))
        return Fill("filled", key, self.orders[key][1], self.quotes[ticker], fee=self.fee)

    def broker_blockers(self, plan: PlanRow) -> Sequence[str]:
        return self.blockers

    def free_cash(self, plan: PlanRow) -> float | None:
        return self.cash

    def tickets(
        self, plan: PlanRow, due: date, buys: Mapping[str, float], day: date, *, ask: bool
    ) -> Mapping[str, Ticketed]:
        out: dict[str, Ticketed] = {}
        for ticker, shares in buys.items():
            key = plan_client_key(plan.id, due, ticker)
            if ticker in self.refuse:
                out[ticker] = Ticketed(client_id=key, reason="a risk rule refused it")
                continue
            self.orders.setdefault(key, (ticker, shares))
            self.asked[key] = ask
            out[ticker] = Ticketed(self.orders[key][1], f"tkt:{key}", key)
        return out

    def outcome(self, plan: PlanRow, ticket_id: str) -> Fill | None:
        return self.outcomes.get(ticket_id)

    def halted(self, plan: PlanRow, day: date) -> bool:
        return self.halt

    def publish(self, event: Event) -> None:
        self.events.append(event)

    def calendar(self, ticker: str | None) -> MarketCalendar:
        return get_calendar("XNYS") if ticker is None else calendar_for_ticker(ticker)

    # for the tests
    def fill_all(self, price: Mapping[str, float] | None = None, fee: float = 0.0) -> None:
        """Every order at the broker fills at ``price`` (its quote)."""
        for key, (ticker, shares) in self.orders.items():
            self.outcomes[f"tkt:{key}"] = Fill(
                "filled", key, shares, (price or self.quotes)[ticker], fee=fee
            )

    def titles(self) -> list[str]:
        return [e.title.split(":")[0] for e in self.events]


def plan_terms(**over: Any) -> PlanTerms:
    base: dict[str, Any] = {
        "name": "Monthly",
        "amount": 200.0,
        "currency": "USD",
        "cadence": "monthly",
        "first_date": date(2026, 3, 2),
        "target": {"kind": "mix", "weights": {"AAA.US": 0.5, "BBB.US": 0.5}},
        "acts": "remind",
    }
    return PlanTerms.model_validate(base | over)


def make_plan(
    state: Any, today: date = date(2026, 3, 1), portfolio_id: str = "pf_x", **over: Any
) -> PlanRow:
    """A plan of ``state.owner``."""
    return create_plan(
        state,
        owner_id=state.owner,
        portfolio_id=portfolio_id,
        terms=plan_terms(**over),
        actor=f"user:{state.owner}",
        today=today,
    )


def plan_dates(state: Any, plan_id: str) -> dict[str, dict[str, Any]]:
    return {
        r["due_date"]: dict(r)
        for r in state.sql("SELECT * FROM invest_plan_dates WHERE plan_id = ?", [plan_id])
    }


def plan_lines(state: Any, plan_id: str, due: str) -> dict[str, dict[str, Any]]:
    return {
        r["ticker"]: dict(r)
        for r in state.sql(
            "SELECT * FROM invest_plan_lines WHERE plan_id = ? AND due_date = ?", [plan_id, due]
        )
    }
