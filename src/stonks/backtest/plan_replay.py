"""Testing a plan on the past (REQ-LEAD-SIM-1, REQ-LEAD-SIM-2, REQ-LEAD-SIM-3).

A plan puts a set amount into a fixed mix on a schedule. A replay runs the
same plan over past prices:

- **The same code as the real plan.** Each due date is worked by
  :func:`plan_step`, which hands the date's money, the plan's carry-over
  and what the plan holds to :func:`~stonks.plans.sizing.size_lines`, the
  step the plan's own run splits its money with (buys only, furthest below
  target first, the broker's lots, the cost model and the cost limit, and
  the share of a ticker with no price kept for it).
  :class:`~stonks.portfolio.contributions.PlanLedger` books it to the cent.
  The due dates come from the caller, so the replay uses the plan's own
  schedule. A parity test gives a replay and
  :func:`~stonks.plans.runner.run_plans` the same inputs and gets the same
  orders and the same carried money.
- **No look-ahead (P12).** A due date buys at the close of the first price
  day on or after it, the day a closed market moves the date to. Values
  use the last close known on each day.
- **The result (REQ-LEAD-SIM-2)** is the money put in, the value, the
  costs, the carried cash, the yearly return on the money put in (the
  money-weighted return of :mod:`stonks.insights.returns`, the plain rate
  over a range shorter than a year) and the worst fall, beside the same
  deposits kept in cash and the same deposits put into one benchmark the
  person picks (fractions, no costs).
- **Start months (REQ-LEAD-SIM-3).** :func:`start_months` replays the plan
  from each month of the data and names the worst and the best start. Every
  start runs for the same number of due dates, so they compare. It also
  compares each with putting the whole amount in at once, and always
  says that this has often done better than spreading it out.

Everything here is pure: prices in, numbers out. No lake, state or clock.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

import pandas as pd

from stonks.backtest.costs import CostModel
from stonks.core.types import Order
from stonks.execution.orders import make_client_id
from stonks.insights.returns import Flow, largest_drawdown, mwr, mwr_is_annualized
from stonks.plans.sizing import BuyRules, Sizing, size_lines
from stonks.portfolio.contributions import DEFAULT_MAX_COST_SHARE, LedgerEntry, PlanLedger
from stonks.portfolio.lots import LotRule

__all__ = [
    "LUMP_SUM_NOTE",
    "Outcome",
    "PlanReplay",
    "ReplayDate",
    "StartMonth",
    "StartMonths",
    "money_outcome",
    "plan_step",
    "replay_plan",
    "start_months",
]

#: Always shown with the start months (REQ-LEAD-SIM-3).
LUMP_SUM_NOTE = (
    "Putting the whole amount in at once has often done better than spreading it out, "
    "because prices have risen more often than they fell. Spreading it out mostly guards "
    "against a bad start."
)
#: A bound on the start months tried, so a long history never stalls a replay.
MAX_START_MONTHS = 600
#: A bound on the due dates of one replay.
MAX_DUE_DATES = 5_000


@dataclass(frozen=True)
class ReplayDate:
    """One due date of a replay."""

    due: date
    #: The price day it bought on: the due date, or the next day with prices.
    traded: date
    deposit: float
    plan: Sizing
    orders: tuple[Order, ...]
    entry: LedgerEntry


@dataclass(frozen=True)
class Outcome:
    """Where the same deposits ended one way (the plan, cash, a benchmark)."""

    name: str
    deposited: float
    value: float
    #: Money-weighted return on the money put in: per year over a year or
    #: more, else the plain rate over the range (``return_is_yearly``).
    money_return: float | None
    return_is_yearly: bool | None
    #: The worst fall from a peak, deposits taken out (0 when it never fell).
    worst_fall: float | None


@dataclass(frozen=True)
class PlanReplay:
    dates: tuple[ReplayDate, ...]
    #: ``(day, value)`` of the plan's holdings plus its carried cash.
    curve: tuple[tuple[date, float], ...]
    deposited: Decimal
    invested: Decimal
    fees: Decimal
    carried: Decimal
    plan: Outcome
    cash: Outcome
    benchmark: Outcome | None

    @property
    def orders(self) -> list[Order]:
        return [o for d in self.dates for o in d.orders]


def plan_step(
    amount: float,
    *,
    ledger: PlanLedger,
    targets: Mapping[str, float],
    prices: Mapping[str, float],
    rules: BuyRules | None = None,
    reserved: Mapping[str, float] | None = None,
) -> Sizing:
    """What one due date buys: ``amount`` plus the plan's carry-over, toward
    ``targets``, beside what the plan already holds. ``reserved``: the money
    earlier dates kept for a ticker they could not buy. The buying step of
    the plan's own run (REQ-LEAD-SIM-1)."""
    return size_lines(
        amount + max(float(ledger.carried), 0.0),
        targets,
        prices,
        ledger.positions(),
        amount=amount,
        reserved=reserved,
        rules=rules,
    )


def _fills(sizing: Sizing) -> list[tuple[str, float, float, float]]:
    """The buys as ``(ticker, shares, fill price, fee)``."""
    return [
        (ln.ticker, ln.shares, ln.fill_price, ln.fee)
        for ln in sizing.lines
        if ln.shares > 0 and ln.fill_price is not None
    ]


def _orders(
    sizing: Sizing, *, as_of: date, strategy_id: str, portfolio_id: str | None
) -> tuple[Order, ...]:
    return tuple(
        Order(
            client_id=make_client_id(
                as_of=as_of,
                strategy_id=strategy_id,
                ticker=ln.ticker,
                side="buy",
                portfolio_id=portfolio_id,
            ),
            ticker=ln.ticker,
            side="buy",
            quantity=ln.shares,
            strategy_id=strategy_id,
        )
        for ln in sizing.lines
        if ln.shares > 0
    )


class _Purse:
    """A plan's money and shares from date to date."""

    def __init__(self, amount: float, targets: Mapping[str, float], rules: BuyRules) -> None:
        if not (math.isfinite(amount) and amount > 0):
            raise ValueError(f"amount must be more than zero, got {amount!r}")
        self.ledger = PlanLedger()
        self._amount, self._targets, self._rules = amount, targets, rules
        self._reserved: dict[str, float] = {}

    def work(self, due: date, prices: Mapping[str, float]) -> tuple[Sizing, LedgerEntry]:
        """Work one due date at ``prices``."""
        sizing = plan_step(
            self._amount,
            ledger=self.ledger,
            targets=self._targets,
            prices=prices,
            rules=self._rules,
            reserved=self._reserved,
        )
        for line in sizing.lines:
            if line.reason == "no_price":
                kept = self._reserved.get(line.ticker, 0.0)
                self._reserved[line.ticker] = round(kept + line.held_back, 2)
            else:  # a date that could buy it used what was kept for it
                self._reserved.pop(line.ticker, None)
        return sizing, self.ledger.record(due, self._amount, _fills(sizing))

    def value(self, prices: Mapping[str, float]) -> float:
        held = self.ledger.positions()
        return sum(q * prices.get(t, 0.0) for t, q in held.items()) + float(self.ledger.carried)


def _closes(closes: pd.DataFrame, end: date | None = None) -> pd.DataFrame:
    """One row per day, oldest first, up to ``end``: non-positive prices
    dropped and the last known close carried forward."""
    index = pd.DatetimeIndex(pd.to_datetime(closes.index)).normalize()
    frame = pd.DataFrame(closes.to_numpy(dtype=float), index=index, columns=closes.columns)
    frame = cast(pd.DataFrame, frame.loc[~index.duplicated(keep="last")]).sort_index()
    if end is not None:
        frame = cast(pd.DataFrame, frame.loc[frame.index <= pd.Timestamp(end)])
    return cast(pd.DataFrame, frame.where(frame > 0).ffill())


def _days(frame: pd.DataFrame) -> list[date]:
    index = cast(pd.DatetimeIndex, frame.index)
    return [date(ts.year, ts.month, ts.day) for ts in index]


def _row(frame: pd.DataFrame, at: int) -> dict[str, float]:
    row = frame.iloc[at]
    return {str(t): float(v) for t, v in row.items() if v is not None and math.isfinite(v)}


def money_outcome(
    name: str,
    curve: Sequence[tuple[date, float]],
    deposits: Sequence[tuple[date, float]],
) -> Outcome:
    """Where ``deposits`` ended: ``curve`` is the value on each day, the
    day's deposit in it. The first deposit is the start of the curve."""
    deposited = sum(a for _, a in deposits)
    value = curve[-1][1] if curve else 0.0
    if not curve or not deposits:
        return Outcome(name, deposited, value, None, None, None)
    first_day, first = deposits[0]
    later = [Flow(d, a) for d, a in deposits[1:]]
    ends = [(first_day, first), (curve[-1][0], value)]
    fall = largest_drawdown(curve, [Flow(d, a) for d, a in deposits if d > curve[0][0]])
    return Outcome(
        name=name,
        deposited=deposited,
        value=value,
        money_return=mwr(ends, later),
        return_is_yearly=mwr_is_annualized(ends),
        worst_fall=None if fall is None else fall[0],
    )


def _rules(
    lots: LotRule | None,
    asset_classes: Mapping[str, str] | None,
    cost_model: CostModel | None,
    max_cost_share: float,
) -> BuyRules:
    return BuyRules(
        lots=lots,
        cost_model=cost_model,
        asset_classes=dict(asset_classes or {}),
        max_cost_share=max_cost_share,
    )


def _trade_rows(days: Sequence[date], due_dates: Sequence[date]) -> list[tuple[int, date]]:
    """Each due date with the row it buys on: the first price day on or
    after it. A due date past the data is left out."""
    rows = [(bisect.bisect_left(days, due), due) for due in sorted(set(due_dates))]
    return [(at, due) for at, due in rows if at < len(days)]


def replay_plan(
    closes: pd.DataFrame,
    *,
    due_dates: Sequence[date],
    amount: float,
    targets: Mapping[str, float],
    lots: LotRule | None = None,
    asset_classes: Mapping[str, str] | None = None,
    cost_model: CostModel | None = None,
    max_cost_share: float = DEFAULT_MAX_COST_SHARE,
    benchmark: str | None = None,
    end: date | None = None,
    strategy_id: str = "plan",
    portfolio_id: str | None = None,
) -> PlanReplay:
    """Replay a plan of ``amount`` per due date into ``targets`` over
    ``closes`` (one column per ticker, one row per day). ``benchmark``: a
    column of ``closes`` that gets the same deposits. ``end``: the last day
    valued (the last row by default). See the module doc."""
    purse = _Purse(amount, targets, _rules(lots, asset_classes, cost_model, max_cost_share))
    if len(due_dates) > MAX_DUE_DATES:
        raise ValueError(f"at most {MAX_DUE_DATES} due dates, got {len(due_dates)}")
    if benchmark is not None and benchmark not in closes.columns:
        raise ValueError(f"no prices for the benchmark {benchmark!r}")
    frame = _closes(closes, end)
    days = _days(frame)
    if not days:
        raise ValueError("no prices to replay the plan on")
    trade_at: dict[int, list[date]] = {}
    for at, due in _trade_rows(days, due_dates):
        trade_at.setdefault(at, []).append(due)
    worked: list[ReplayDate] = []
    curve: list[tuple[date, float]] = []
    cash_curve: list[tuple[date, float]] = []
    bench_curve: list[tuple[date, float]] = []
    deposits: list[tuple[date, float]] = []
    bench_units = 0.0
    put_in = 0.0
    started = False
    for at, day in enumerate(days):
        prices = _row(frame, at)
        for due in trade_at.get(at, []):
            sizing, entry = purse.work(due, prices)
            orders = _orders(sizing, as_of=day, strategy_id=strategy_id, portfolio_id=portfolio_id)
            worked.append(ReplayDate(due, day, amount, sizing, orders, entry))
            deposits.append((day, amount))
            put_in += amount
            if benchmark is not None and (price := prices.get(benchmark)):
                bench_units += amount / price
            started = True
        if not started:
            continue
        curve.append((day, purse.value(prices)))
        cash_curve.append((day, put_in))
        if benchmark is not None:
            bench_curve.append((day, bench_units * prices.get(benchmark, 0.0)))
    if not worked:
        raise ValueError("no due date falls inside the prices")
    totals = purse.ledger.totals()
    return PlanReplay(
        dates=tuple(worked),
        curve=tuple(curve),
        deposited=totals.deposited,
        invested=totals.invested,
        fees=totals.fees,
        carried=totals.carried,
        plan=money_outcome("plan", curve, deposits),
        cash=money_outcome("cash", cash_curve, deposits),
        benchmark=None if benchmark is None else money_outcome(benchmark, bench_curve, deposits),
    )


@dataclass(frozen=True)
class StartMonth:
    #: ``YYYY-MM``.
    month: str
    money_return: float
    #: Whether putting the whole amount in on the first date ended higher.
    lump_sum_better: bool


@dataclass(frozen=True)
class StartMonths:
    tried: tuple[StartMonth, ...]
    worst: StartMonth | None
    best: StartMonth | None
    #: Due dates of each start.
    dates: int = 0
    note: str = LUMP_SUM_NOTE

    @property
    def lump_sum_better(self) -> int:
        """How many of the start months did better all at once."""
        return sum(m.lump_sum_better for m in self.tried)


def start_months(
    closes: pd.DataFrame,
    *,
    schedule: Callable[[date], Sequence[date]],
    amount: float,
    targets: Mapping[str, float],
    lots: LotRule | None = None,
    asset_classes: Mapping[str, str] | None = None,
    cost_model: CostModel | None = None,
    max_cost_share: float = DEFAULT_MAX_COST_SHARE,
) -> StartMonths:
    """Replay the plan from the first price day of each month of
    ``closes``. ``schedule(first)`` gives the plan's due dates when it
    starts on ``first``. A start whose last due date lies past the data is
    left out. Each replay is valued on its own last due date, beside the
    whole amount put in on its first date."""
    frame = _closes(closes)
    days = _days(frame)
    if not days:
        return StartMonths((), None, None)
    rules = _rules(lots, asset_classes, cost_model, max_cost_share)
    firsts: list[date] = []
    for day in days:
        if not firsts or (day.year, day.month) != (firsts[-1].year, firsts[-1].month):
            firsts.append(day)
    rows: dict[int, dict[str, float]] = {}

    def prices(at: int) -> dict[str, float]:
        if at not in rows:
            rows[at] = _row(frame, at)
        return rows[at]

    tried: list[StartMonth] = []
    longest = 0
    for first in firsts[:MAX_START_MONTHS]:
        dates = sorted(set(schedule(first)))
        if not dates or dates[-1] > days[-1]:
            continue
        # valued on the day the last date buys, never past it
        trades = _trade_rows(days, dates)
        spread = _Purse(amount, targets, rules)
        for at, due in trades:
            spread.work(due, prices(at))
        lump = _Purse(amount * len(dates), targets, rules)
        lump.work(dates[0], prices(trades[0][0]))
        last = trades[-1][0]
        value = spread.value(prices(last))
        ends = [(days[trades[0][0]], amount), (days[last], value)]
        made = mwr(ends, [Flow(days[at], amount) for at, _ in trades[1:]])
        if made is None:
            continue
        longest = max(longest, len(dates))
        tried.append(
            StartMonth(
                month=first.strftime("%Y-%m"),
                money_return=made,
                lump_sum_better=lump.value(prices(last)) > value,
            )
        )
    if not tried:
        return StartMonths((), None, None)
    ranked = sorted(tried, key=lambda m: (m.money_return, m.month))
    return StartMonths(tuple(tried), worst=ranked[0], best=ranked[-1], dates=longest)
