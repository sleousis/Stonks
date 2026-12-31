"""What the API, the CLI and MCP show of a regular investing plan."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.buyable import BuyableView
from stonks.app.planner import RebalancePlanView
from stonks.app.serialize import UtcDatetime
from stonks.plans.sizing import REASONS
from stonks.plans.splits import SplitQuestion
from stonks.plans.terms import PlanTerms

__all__ = [
    "PlanAction",
    "PlanAnswer",
    "PlanBrokerPath",
    "PlanBuyLineView",
    "PlanCostDateView",
    "PlanCostView",
    "PlanCreate",
    "PlanDateView",
    "PlanDraftCreate",
    "PlanDraftView",
    "PlanDriftView",
    "PlanLimitCutView",
    "PlanLineMark",
    "PlanMoneyChoice",
    "PlanNextView",
    "PlanOutcomeView",
    "PlanOwnPlanLine",
    "PlanOwnPlanView",
    "PlanPreviewAsk",
    "PlanPreviewView",
    "PlanRebalanceView",
    "PlanReplayPoint",
    "PlanReplayView",
    "PlanRunView",
    "PlanSavingView",
    "PlanStopView",
    "PlanTotalsView",
    "PlanView",
    "PlanWholeFundAnswer",
    "PlanWholeFundView",
    "SplitQuestionView",
    "aware",
    "line_view",
]

PlanAction = Literal["pause", "resume", "skip", "end"]
PlanBookName = Literal["own", "paper", "broker_paper", "real"]


class PlanCreate(PlanTerms):
    """A new plan: its terms and the portfolio it puts money into."""

    portfolio_id: str = Field(min_length=1, max_length=64)


class PlanPreviewAsk(PlanCreate):
    """Terms to try before they are saved."""

    plan_id: str | None = Field(
        default=None, max_length=64, description="They would change this plan."
    )


class PlanTotalsView(BaseModel):
    """The plan's money so far. ``deposited`` is always invested + fees +
    waiting + carried."""

    currency: str
    deposited: float = Field(description="All money put in by finished dates.")
    invested: float
    fees: float
    waiting: float = Field(description="Money of lines that wait for you or for an order.")
    carried: float = Field(description="What is left for the next date.")


class PlanCostDateView(BaseModel):
    due_date: date
    planned: float | None = Field(description="What the date was expected to cost.")
    real: float = Field(description="Its commissions and what changing money cost.")
    conversion_unknown: bool = Field(
        default=False, description="Your broker did not report what changing money cost."
    )


class PlanCostView(BaseModel):
    """What the plan has really cost so far, beside what was expected."""

    currency: str
    dates: list[PlanCostDateView]
    cost: float
    put_in: float
    share: float | None = Field(description="cost over all money put in, as a fraction.")
    conversion_unknown: bool = False


class PlanWholeFundView(BaseModel):
    """A plan of one fund: whether it may be the whole of the portfolio."""

    ticker: str
    names: int = Field(description="Holdings of the fund that Stonks can see.")
    largest: float = Field(description="Its largest part, as a fraction of the fund.")
    list_as_of: date | None = None
    cap: float = Field(description="The portfolio's limit for one ticker.")
    problem: str | None = Field(
        default=None, description="Why the fund is not broad enough. Null when it is."
    )
    confirmed_at: UtcDatetime | None = Field(
        default=None, description="When you said the fund may be the whole mix."
    )


class PlanOwnPlanLine(BaseModel):
    ticker: str
    amount: float
    currency: str
    below_minimum: bool = Field(description="Less than the broker's plan takes.")


class PlanOwnPlanView(BaseModel):
    """The broker's own recurring plan, which you set up there by hand. It
    buys parts of a share. Stonks sends no order for it."""

    broker: str
    better: bool = Field(
        description="A few tickers, and a large part of each amount would wait for a whole share."
    )
    idle_share: float | None = Field(
        default=None, description="The part of a date's money whole shares would leave waiting."
    )
    min_amount: float
    min_currency: str
    clients_of: str
    currency: str
    cadence: Literal["weekly", "monthly", "quarterly"]
    first_date: date
    lines: list[PlanOwnPlanLine]
    running: bool = Field(description="This plan already lists what the broker's plan buys.")


class PlanBuyLineView(BaseModel):
    ticker: str
    currency: str = Field(description="The currency of every money figure here, the plan's.")
    trade_date: date = Field(description="The open day of the ticker's exchange for the date.")
    shares: float = Field(description="About how many shares to buy.")
    money: float = Field(description="The money of the line, in the plan's currency.")
    price: float | None = Field(description="The price the shares were worked out at.")
    price_date: date | None = Field(description="The date of that price.")
    reason: str | None = Field(default=None, description="Why the line buys nothing.")
    status: Literal["open", "done", "changed", "skipped", "ordered", "refused"]
    held_back: float = Field(
        default=0.0, description="Money of this date kept for the ticker, which cannot be bought."
    )
    entered_by_you: bool = Field(
        default=False,
        description="The person typed what they bought. Their own record, never a Stonks fill.",
    )
    from_broker_sync: bool = Field(
        default=False,
        description="Your broker's own plan bought it, and its synced trade filled in the line.",
    )
    entered_shares: float | None = None
    entered_price: float | None = None
    entered_fee: float | None = None
    entered_at: UtcDatetime | None = None
    order_client_id: str | None = Field(default=None, description="The order for the line.")
    ticket_id: str | None = Field(default=None, description="Its order ticket at a broker.")
    filled_shares: float | None = None
    fill_price: float | None = None
    fill_fee: float | None = None
    split_factor: float = Field(
        default=1.0, description="Today's shares per share of the line, after later splits."
    )
    listed_shares: float | None = Field(
        default=None, description="What an open list said before a split changed it."
    )
    listed_price: float | None = None
    note: str | None = None


class PlanDateView(BaseModel):
    due_date: date
    state: Literal["working", "bought", "reminded", "carried", "skipped", "missed"]
    reason: str | None = None
    book: PlanBookName = Field(
        default="own",
        description="Whose money the date used: own (you bought at your own broker), paper,"
        " broker_paper (your broker's paper account) or real.",
    )
    answer: Literal["waiting", "approved", "declined"] | None = Field(
        default=None, description="Ask me first on paper: waiting for your yes, or what you said."
    )
    money_choice: Literal["asked", "skip", "invest_what_arrived", "wait"] | None = Field(
        default=None,
        description="The money never reached your broker: asked, or what you chose. No answer is"
        " the same as skip.",
    )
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
    conversion_fee: float | None = Field(
        default=None, description="What changing money for the listed buys should cost."
    )
    conversions: int = Field(default=0, description="Currencies the date changes money into.")
    minimum_conversion_fee: float | None = Field(
        default=None, description="The least those conversions cost, whatever the amount."
    )
    conversion_charged: bool = Field(
        default=True, description="False on paper, where changing money costs nothing."
    )
    unknown_currencies: list[str] = Field(
        default_factory=list, description="No exchange rate, so their cost is not known."
    )
    fee_share: float | None = Field(
        default=None, description="Every cost of the date over the amount."
    )
    fee_warning: bool = Field(default=False, description="The cost is above 1% of the amount.")
    standing_order_by: date | None = Field(
        default=None,
        description="The latest day the money should leave your bank. Stonks never moves it. Null"
        " while the plan is on paper.",
    )


class PlanStopView(BaseModel):
    """A ticker the plan does not buy now. Its share of the money is kept."""

    ticker: str
    kind: Literal["delisted", "merged", "suspended", "not_buyable"]
    reason: str
    since: date | None = None
    kept: float = Field(default=0.0, description="The money kept for it so far.")


class PlanWeightView(BaseModel):
    ticker: str
    target: float
    now: float


class PlanDriftView(BaseModel):
    """How far what the plan holds is from its mix (REQ-LEAD-BUY-6)."""

    largest: float = Field(description="The largest distance of one ticker, as a fraction.")
    band: float = Field(description="The distance you allow before a rebalance is suggested.")
    suggest: bool = Field(description="A ticker is outside the band.")
    weights: list[PlanWeightView] = Field(default_factory=list)


class PlanBrokerPath(BaseModel):
    """What a plan still needs before it may buy at your broker."""

    paper_days: int
    paper_days_needed: int
    missing: list[str] = Field(description="Every open point, in plain words. Empty when ready.")
    live: bool = Field(
        default=False,
        description="The portfolio's live stage trades real money. False: an order would go to"
        " your broker's paper account.",
    )


class PlanDraftCreate(BaseModel):
    """A change to a plan for the person to look at first."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["change", "pause", "resume", "skip", "end"]
    terms: PlanTerms | None = Field(default=None, description="The new terms, for change.")


class PlanDraftView(BaseModel):
    id: str
    plan_id: str
    action: Literal["change", "pause", "resume", "skip", "end"]
    terms: PlanTerms | None = None
    status: Literal["open", "applied", "discarded"]
    created_by: str = Field(description="you, the assistant or an API token.")
    created_at: UtcDatetime


class PlanView(BaseModel):
    id: str
    portfolio_id: str
    portfolio_name: str | None = None
    status: Literal["active", "paused", "ended"]
    version: int
    terms: PlanTerms
    next_book: PlanBookName = Field(description="Whose money the next date uses.")
    money: Literal["paper", "real"] = Field(
        description="paper: a simulated portfolio or a broker's paper account, no real money"
        " moves. real: your own money, by hand or through your broker."
    )
    skip_date: date | None = None
    currency: str = Field(description="The currency of the plan's money and its costs.")
    carried: float = Field(description="What the plan carries into its next date.")
    holdings: dict[str, float] = Field(
        default_factory=dict, description="Shares the plan bought so far, per ticker."
    )
    next: PlanNextView | None = None
    stops: list[PlanStopView] = Field(default_factory=list)
    halts: list[str] = Field(
        default_factory=list, description="Halts in force. The plan buys nothing while one stands."
    )
    drift: PlanDriftView | None = None
    broker: PlanBrokerPath | None = Field(
        default=None, description="A fixed mix plan on a portfolio at a broker."
    )
    totals: PlanTotalsView | None = None
    cost: PlanCostView | None = None
    whole_fund: PlanWholeFundView | None = Field(
        default=None, description="Only for a fixed mix of one ticker that Stonks buys."
    )
    own_plan: PlanOwnPlanView | None = Field(
        default=None, description="Only on a portfolio at a broker that has one."
    )
    drafts: list[PlanDraftView] = Field(
        default_factory=list, description="Changes that wait for you to apply or discard them."
    )
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SplitQuestionView(BaseModel):
    """The 409 of a mark whose numbers look like shares from before a split."""

    ticker: str
    factor: float = Field(description="New shares per old share.")
    old_shares: float
    old_price: float | None
    new_shares: float
    new_price: float | None

    @classmethod
    def of(cls, q: SplitQuestion) -> SplitQuestionView:
        return cls(
            ticker=q.ticker,
            factor=q.factor,
            old_shares=q.before.shares,
            old_price=q.before.price,
            new_shares=q.after.shares,
            new_price=q.after.price,
        )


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
    counted: Literal["old", "new"] | None = Field(
        default=None,
        description="After a split: whether your numbers count shares from before it (old) or"
        " after it (new). Asked for with a 409 when they look like old shares.",
    )


class PlanAnswer(BaseModel):
    """Your answer to a list that asked first."""

    model_config = ConfigDict(extra="forbid")

    yes: bool


class PlanMoneyChoice(BaseModel):
    """What to do with a date missed because its money never came."""

    model_config = ConfigDict(extra="forbid")

    choice: Literal["skip", "invest_what_arrived", "wait"] = "skip"


class PlanWholeFundAnswer(BaseModel):
    """Whether this one fund may be the whole of the plan."""

    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(min_length=1, max_length=40)
    yes: bool


class PlanRunView(BaseModel):
    as_of: date
    plans: int
    worked: int
    skipped: int
    missed: int
    waiting: int
    failed: int


class PlanSavingView(BaseModel):
    """A ticker whose one share costs more than the plan's amount."""

    ticker: str
    price: float
    dates: int = Field(description="About how many dates of saving until the first share.")
    months: int = Field(description="The same as months.")
    far: bool = Field(default=False, description="Longer than can be worked out: decades.")


class PlanLimitCutView(BaseModel):
    ticker: str
    rule: str
    asked: float
    allowed: float
    reason: str


class PlanPreviewView(BaseModel):
    """What a plan would do, before it is saved."""

    next: PlanNextView | None = None
    saving: list[PlanSavingView] = Field(default_factory=list)
    limits: list[PlanLimitCutView] = Field(
        default_factory=list, description="Limits of the portfolio that would cut a buy."
    )
    buyable: BuyableView | None = None
    whole_fund: PlanWholeFundView | None = None
    own_plan: PlanOwnPlanView | None = None
    problems: list[str] = Field(
        default_factory=list, description="Why these terms cannot be saved. Empty when they can."
    )


class PlanRebalanceView(BaseModel):
    """The trades of a full rebalance of what the plan holds. Nothing is
    ordered: a plan never sells by itself."""

    drift: PlanDriftView
    trades: RebalancePlanView
    targets: dict[str, float] = Field(
        default_factory=dict,
        description="Weights of the whole portfolio, for the rebalancing planner. Empty when"
        " you trade by hand at your own broker.",
    )
    tax_known: bool = Field(description="False: the plan has no tax lots for what you bought.")


class PlanReplayPoint(BaseModel):
    day: date
    currency: str = Field(description="The plan's currency.")
    value: float
    deposited: float


class PlanOutcomeView(BaseModel):
    name: str
    currency: str = Field(description="The plan's currency.")
    deposited: float
    value: float
    money_return: float | None = Field(description="Return on the money put in.")
    return_is_yearly: bool | None = Field(description="False: a range shorter than a year.")
    worst_fall: float | None


class PlanStartMonthView(BaseModel):
    month: str = Field(description="YYYY-MM.")
    money_return: float = Field(description="Return on the money put in.")
    lump_sum_better: bool = Field(
        description="The whole amount put in on the first date would have ended higher."
    )


class PlanStartMonthsView(BaseModel):
    """The plan started in every month of the range (REQ-LEAD-SIM-3), each
    start run for the same number of dates."""

    tried: int = Field(description="Start months tried.")
    dates: int = Field(description="Due dates of each start.")
    return_is_yearly: bool
    worst: PlanStartMonthView
    best: PlanStartMonthView
    lump_sum_better: int = Field(
        description="Start months in which the whole amount at once ended higher."
    )
    note: str


class PlanReplayView(BaseModel):
    """The plan's own terms over past prices, beside cash and a benchmark."""

    start: date
    end: date
    dates: int = Field(description="Due dates worked.")
    currency: str = Field(description="The plan's currency.")
    invested: float
    fees: float
    carried: float
    plan: PlanOutcomeView
    cash: PlanOutcomeView
    benchmark: PlanOutcomeView | None = None
    curve: list[PlanReplayPoint] = Field(default_factory=list)
    start_months: PlanStartMonthsView | None = Field(
        default=None, description="Null when the range is too short to compare start months."
    )
    notes: list[str] = Field(default_factory=list)


def aware(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def line_view(row: Mapping[str, Any], currency: str) -> PlanBuyLineView:
    entered = row["status"] in ("done", "changed")
    synced = row["broker_trade_id"] is not None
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
        held_back=float(row["held_back"] or 0.0),
        entered_by_you=entered and not synced,
        from_broker_sync=synced,
        entered_shares=row["entered_shares"] if entered else None,
        entered_price=row["entered_price"] if entered else None,
        entered_fee=row["entered_fee"] if entered else None,
        entered_at=aware(row["entered_at"]) if entered and row["entered_at"] else None,
        order_client_id=row["order_client_id"],
        ticket_id=row["ticket_id"],
        filled_shares=row["filled_shares"],
        fill_price=row["fill_price"],
        fill_fee=row["fill_fee"],
        split_factor=float(row["split_factor"] or 1.0),
        listed_shares=row["listed_shares"],
        listed_price=row["listed_price"],
        note=row["note"],
    )
