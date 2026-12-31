"""The intraday backtest on the event driver (roadmap 21.2.2).

:class:`IntradayBacktester` replays lake bars through the same loop a live
run uses:

```
LakeBarSource -> EventDriver -> fills (priority -10) -> DecisionStep (0)
```

- :class:`~stonks.streaming.sources.lake_bars.LakeBarSource` yields the
  window's bars in time order and moves a
  :class:`~stonks.core.clock.FakeClock`.
- :class:`~stonks.engine.driver.EventDriver` groups them into bar closes.
- On each bar close the fills handler runs first: it fills the orders
  queued on the previous close at this bar's opens (P21), marks the book at
  the closes (carried forward per ticker) and records equity.
- Then :class:`~stonks.engine.step.DecisionStep` decides through
  ``build_orders`` with a point-in-time view of the lake and queues the
  orders for the next bar. A new decision replaces what is still queued.

The execution convention matches :class:`~stonks.backtest.engine.Backtester`
exactly (next bar open, carried remainders, financing accrual per bar), so
on the same minute bars and the same strategies the two give the same
fills and the same equity curve. The unit tests hold that parity.

Corporate actions, point-in-time membership and short books follow the
bar backtester (REQ-ADV-ENGINE-9), with the same helpers:

- **Corporate actions** (:mod:`stonks.backtest.corporate_actions`): an
  event takes effect on its ticker's first bar dated on or after the
  ex-date, before that bar's fills. A split multiplies the held quantity
  and re-sizes the queued orders, a dividend credits cash net of
  ``dividend_withholding_rate``. Each one is listed in
  ``BacktestReport.corporate_actions``. The bars stay raw, as in the bar
  backtester at a minute interval.
- **Point-in-time membership** (:mod:`stonks.backtest.membership`): with
  ``universe_id`` only that day's members are scored, buys of other names
  are dropped and holdings that left are sold (shorts covered).
- **Short books**: with ``allow_short`` (the broker must allow shorts too)
  strategies that support shorts may sell short, orders are split at zero
  against the position, margin calls and borrow recalls queue forced
  closes, and the report carries the short book (financing, forced orders,
  exposure).

Not here yet: delisting settlement, the broker's lagged market statistics
(the bar backtester keeps them), and the intraday router of 21.2.3, which
will replace the fills handler.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from stonks.backtest.calendar import calendar_for_universe
from stonks.backtest.corporate_actions import (
    CorporateActionRecord,
    CorporateActionSchedule,
    adjust_orders_for_split,
    apply_to_portfolio,
)
from stonks.backtest.membership import (
    MemberSpans,
    enforce_membership,
    load_membership,
    members_on,
)
from stonks.backtest.report import (
    BacktestReport,
    ExposurePoint,
    ShortBookReport,
    compute_report,
    periods_per_year,
)
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.cancel import checkpoint
from stonks.core.clock import FakeClock
from stonks.core.corporate_actions import CorporateActionsProvider, Split
from stonks.core.entries import OpenLots, naive_utc
from stonks.core.interval import Interval
from stonks.core.progress import NOOP, StepHandle
from stonks.core.progress import step as progress_step
from stonks.core.protocols import Strategy
from stonks.core.timing import measure, timed
from stonks.core.types import AssetClass, Order, Portfolio
from stonks.engine.driver import BarClose, DriverStats, EventDriver
from stonks.engine.sessions import NO_HALTS, HaltTable, SessionRules
from stonks.engine.step import DecisionStep, StepBook, StepDecision
from stonks.execution.orders import classify
from stonks.logging import get_logger
from stonks.portfolio.settings import ConstructionSettings
from stonks.streaming.sources.lake_bars import LakeBarSource

if TYPE_CHECKING:
    from stonks.config import RiskPolicy
    from stonks.universes.member_series import ReusedSpan

_log = get_logger("stonks.backtest.intraday")

#: The one book of an intraday backtest.
BOOK_ID = "backtest"


@dataclass(frozen=True)
class IntradayBacktestConfig:
    """``start`` and ``end`` are days (the whole day, UTC) or aware or naive
    UTC datetimes (``end`` exclusive: bars that close by it)."""

    start: date | datetime
    end: date | datetime
    universe: Sequence[str]
    interval: Interval = Interval.MIN_1
    threshold: float = 0.0
    construction: str | ConstructionSettings = field(default_factory=ConstructionSettings)
    #: Capital share per strategy, in strategy order (``None`` = equal).
    strategy_weights: Sequence[float] | None = None
    risk: RiskPolicy | None = None
    #: ``None``: no session gate (parity with the bar backtester).
    sessions: SessionRules | None = None
    halts: HaltTable = NO_HALTS
    #: Fraction of each cash dividend withheld as tax (0 = credit in full).
    dividend_withholding_rate: float = 0.0
    #: Stored universe whose membership spans gate trading (``None``: every
    #: universe ticker on every bar).
    universe_id: str | None = None
    #: Member spans whose key holds a later company's bars (``None``: found
    #: in the lake), as ``BacktestConfig.reused_members``.
    reused_members: tuple[ReusedSpan, ...] | None = None
    #: The book may hold short positions. The broker must allow shorts too.
    allow_short: bool = False
    #: The names a strategy that ranks sees, besides the tickers it declares
    #: (``BacktestConfig.listed_tickers``). ``None``: the universe.
    listed_tickers: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.dividend_withholding_rate <= 1.0:
            raise ValueError(
                f"dividend_withholding_rate must be in [0, 1], got {self.dividend_withholding_rate}"
            )
        if not self.interval.is_intraday:
            raise ValueError(
                f"the intraday backtest needs an intraday interval, got {self.interval.code}"
            )
        if isinstance(self.construction, str):
            object.__setattr__(self, "construction", ConstructionSettings(method=self.construction))

    @property
    def construction_settings(self) -> ConstructionSettings:
        return self.construction  # type: ignore[return-value]

    def window(self) -> tuple[datetime, datetime]:
        """The source window as aware UTC instants."""
        return _instant(self.start, end=False), _instant(self.end, end=True)


def _instant(value: date | datetime, *, end: bool) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    day = value + timedelta(days=1) if end else value
    return datetime.combine(day, time.min, tzinfo=UTC)


class IntradayBacktester:
    def __init__(
        self,
        strategies: Sequence[Strategy],
        broker: SimulatedBroker,
        lake: Any,
        config: IntradayBacktestConfig,
        *,
        corporate_actions: CorporateActionsProvider | None = None,
    ) -> None:
        if not strategies:
            raise ValueError("the intraday backtest needs at least one strategy")
        self._strategies = list(strategies)
        self._broker = broker
        self._lake = lake
        self._config = config
        if corporate_actions is None:
            from stonks.store.corporate_actions import LakeCorporateActions

            corporate_actions = LakeCorporateActions(lake)
        self._corporate_actions = corporate_actions
        self.decisions: list[StepDecision] = []
        #: The close each order was decided at, by client id (TCA).
        self.decision_prices: dict[str, float] = {}
        self.driver_stats: DriverStats | None = None
        self._reset()

    def _reset(self) -> None:
        self.decisions = []
        self.decision_prices = {}
        self._pending: list[Order] = []
        self._decided_at: dict[str, datetime] = {}
        self._roots: dict[str, str] = {}
        self._parts: dict[str, int] = {}
        self._marks: dict[str, float] = {}
        self._traded: set[str] = set()
        self._open_lots = OpenLots()
        self._equity_dates: list[datetime] = []
        self._equity: list[float] = []
        self._applied: list[CorporateActionRecord] = []
        self._schedule = CorporateActionSchedule(self._corporate_actions.load([]))
        self._membership: MemberSpans | None = None
        self._exposure: list[ExposurePoint] = []
        self._simulating: StepHandle = NOOP
        self._day = -1
        #: Margin-call closes and recall covers queued in the run.
        self.forced_orders: list[Order] = []

    # ---- the run -----------------------------------------------------------------

    def run(self) -> BacktestReport:
        with measure() as clock:  # REQ-LEAD-SPEED-6
            report = self._run()
        return replace(report, timing=clock.split())

    def _run(self) -> BacktestReport:
        self._reset()
        config = self._config
        broker_short = bool(getattr(self._broker, "allow_short", False))
        if broker_short != config.allow_short:
            raise ValueError(
                "IntradayBacktestConfig.allow_short and the broker's allow_short must agree "
                f"(config {config.allow_short}, broker {broker_short})"
            )
        self._schedule = CorporateActionSchedule(
            self._corporate_actions.load(list(config.universe))
        )
        self._membership = load_membership(
            self._lake, config.universe_id, config.universe, config.end, config.reused_members
        )
        start, end = config.window()
        clock = FakeClock(start)
        source = LakeBarSource(
            self._lake, start=start, end=end, interval=config.interval, clock=clock
        )
        driver = EventDriver(source, clock=clock, interval=config.interval)
        keys = [str(i) for i in range(len(self._strategies))]
        weights = config.strategy_weights
        book = StepBook(
            id=BOOK_ID,
            construction=config.construction_settings,
            risk=config.risk,
            strategy_weights=None if weights is None else dict(zip(keys, weights, strict=True)),
            sessions=config.sessions,
            allow_short=config.allow_short,
        )
        step = DecisionStep(
            dict(zip(keys, self._strategies, strict=True)),
            [book],
            self._lake,
            universe=config.universe,
            portfolio=lambda _book: self._priced_book(),
            interval=config.interval,
            on_decision=self._queue,
            threshold=config.threshold,
            halts=config.halts,
            members=lambda as_of: members_on(self._membership, as_of),
            listed=config.listed_tickers,
        )
        self._step = step
        asset_classes: dict[str, AssetClass] = step.asset_classes  # type: ignore[assignment]
        self._broker.set_asset_classes(asset_classes)
        self._broker.set_interval(config.interval)
        driver.register(self._on_bar_close, name="fills", priority=-10)
        driver.register(step, name=step.name)
        with progress_step("simulate", "Simulating", total=self._days(), unit="day") as simulating:
            self._simulating = simulating
            self.driver_stats = driver.run(list(config.universe))
        if self.driver_stats.total_handler_errors:
            raise RuntimeError(
                f"intraday backtest handlers failed: {self.driver_stats.handler_errors}"
            )
        if self._pending:
            _log.debug("unfilled_orders_at_end", count=len(self._pending))
        classes: set[AssetClass] = {asset_classes.get(t, "equity") for t in self._traded}
        with timed("reporting"):
            report = compute_report(
                ",".join(s.id for s in self._strategies),
                self._equity_dates,
                self._equity,
                periods_per_year=periods_per_year(config.interval, classes),
                corporate_actions=self._applied,
                sessions_per_year=calendar_for_universe(classes).sessions_per_year,
            )
        if not config.allow_short:
            return report
        return replace(
            report,
            short_book=ShortBookReport(
                financing=tuple(getattr(self._broker, "financing", ())),
                forced_orders=tuple(self.forced_orders),
                exposure=tuple(self._exposure),
            ),
        )

    def _days(self) -> int:
        """The calendar days of the window: what the progress counts."""
        start, end = self._config.window()
        return max((end - start).days, 1)

    # ---- handlers ------------------------------------------------------------------

    def _priced_book(self) -> Portfolio:
        """The book with what each position cost, for the strategies' stops."""
        portfolio = self._broker.fetch_portfolio()
        portfolio.entries = self._open_lots.entries(portfolio.positions)
        return portfolio

    def _on_bar_close(self, event: BarClose) -> None:
        """Fills at this bar's opens, then marks and equity at its closes.
        A cancelled job stops here, within one bar (REQ-ADV-XC-6)."""
        checkpoint()
        as_of = (event.at - event.interval.to_timedelta()).astimezone(UTC).replace(tzinfo=None)
        if (day := (event.at - self._config.window()[0]).days) != self._day:
            self._day = day
            self._simulating.update(done=max(day, 0), detail=as_of.date().isoformat())
        self._broker.accrue(as_of)
        self._apply_corporate_actions(event, as_of)
        if self._pending:
            self._pending = self._fill(event, as_of)
        for bar in event.bars:
            self._marks[bar.ticker] = bar.close
            self._traded.add(bar.ticker)
        self._broker.set_prices(dict(self._marks), as_of=as_of)
        portfolio = self._broker.fetch_portfolio()
        equity = portfolio.total_value(self._marks)
        self._equity_dates.append(as_of)
        self._equity.append(equity)
        if self._config.allow_short:
            self._exposure.append(ExposurePoint.of(as_of, portfolio, self._marks, equity))

    def _apply_corporate_actions(self, event: BarClose, as_of: datetime) -> None:
        """Every event due for a ticker with a bar in ``event``, before its
        fills (the bar backtester's step 0b)."""
        day = as_of.date()
        portfolio = self._broker.fetch_portfolio()
        for bar in event.bars:
            for action in self._schedule.due(bar.ticker, day):
                if isinstance(action, Split):
                    self._pending = adjust_orders_for_split(self._pending, action)
                    self._broker.rescale_cost(bar.ticker, action.ratio)
                    self._open_lots.split(bar.ticker, action.ratio)
                record = apply_to_portfolio(
                    portfolio,
                    action,
                    as_of,
                    withholding_rate=self._config.dividend_withholding_rate,
                )
                if record is not None:
                    self._applied.append(record)

    def _queue(self, decision: StepDecision) -> None:
        """A new decision replaces every queued order. Membership and, in a
        short book, the forced closes apply to it as in the bar backtester."""
        self.decisions.append(decision)
        orders = list(decision.orders)
        members = members_on(self._membership, decision.as_of)
        if members is not None:
            orders = enforce_membership(
                orders,
                members,
                decision.as_of,
                self._broker.fetch_portfolio().positions,
                allow_short=self._config.allow_short,
            )
        self._pending = orders
        self._decided_at = {o.client_id: decision.as_of for o in self._pending}
        for order in self._pending:
            if order.decision_price is not None:
                self.decision_prices.setdefault(order.client_id, order.decision_price)
        if self._config.allow_short:
            self._force_closes(decision.as_of)

    def _force_closes(self, as_of: datetime) -> None:
        """Queue the margin-call closes and recall covers; they replace the
        other orders queued for their tickers."""
        forced: dict[str, Order] = {}
        plan = self._broker.margin_call()
        if plan:
            _log.warning("margin_call", bar=as_of.isoformat(), plan=plan)
        for ticker, qty in plan:
            side = "buy" if qty > 0 else "sell"
            token = "cover" if qty > 0 else "sell"
            forced[ticker] = Order(
                client_id=f"margin:{as_of.isoformat()}:{ticker}:{token}",
                ticker=ticker,
                side=side,
                quantity=abs(qty),
                strategy_id="margin",
                position_effect="close",
            )
        positions = self._broker.fetch_portfolio().positions
        for ticker in self._broker.recalled(as_of):
            forced[ticker] = Order(
                client_id=f"recall:{as_of.isoformat()}:{ticker}:cover",
                ticker=ticker,
                side="buy",
                quantity=-positions[ticker],
                strategy_id="recall",
                position_effect="close",
            )
        if not forced:
            return
        for order in forced.values():
            self._decided_at[order.client_id] = as_of
            mark = self._marks.get(order.ticker)
            if mark is not None:
                self.decision_prices.setdefault(order.client_id, mark)
        self.forced_orders.extend(forced.values())
        self._pending = [o for o in self._pending if o.ticker not in forced] + list(forced.values())

    @timed("filling")
    def _fill(self, event: BarClose, as_of: datetime) -> list[Order]:
        bars = {b.ticker: b for b in event.bars if b.open > 0}
        self._broker.set_prices(
            {t: b.open for t, b in bars.items()},
            as_of=as_of,
            volumes={t: float(b.volume) for t, b in bars.items()},
            highs={t: b.high for t, b in bars.items()},
            lows={t: b.low for t, b in bars.items()},
            marks=self._marks if self._config.allow_short else None,
        )
        waiting: list[Order] = []
        for order in self._legs(self._pending):
            if order.ticker not in bars:
                waiting.append(order)
                continue
            fill = self._broker.place_order(order, decided_at=self._decided_at.get(order.client_id))
            if fill is not None:
                self._step.record_fill(BOOK_ID, order.ticker, order.strategy_id)
                self._open_lots.fill(
                    fill.ticker, fill.signed_quantity, fill.price, naive_utc(fill.filled_at)
                )
            rest = self._broker.unfilled_quantity(order.client_id)
            if rest > 0:
                waiting.append(self._carry(order, rest, as_of))
        return waiting

    def _legs(self, pending: list[Order]) -> list[Order]:
        """``pending`` as placed: unchanged in a long-only run; split at zero
        against the position in a run that allows shorts (a leg keeps its
        root's decision time), as the bar backtester does."""
        if not self._config.allow_short:
            return pending
        positions = dict(self._broker.fetch_portfolio().positions)
        out: list[Order] = []
        for order in pending:
            legs = (
                [order]
                if order.position_effect is not None
                else classify(order, positions.get(order.ticker, 0.0))
            )
            for leg in legs:
                if leg.client_id != order.client_id and order.client_id in self._decided_at:
                    self._decided_at[leg.client_id] = self._decided_at[order.client_id]
                signed = leg.quantity if leg.side == "buy" else -leg.quantity
                positions[leg.ticker] = positions.get(leg.ticker, 0.0) + signed
                out.append(leg)
        return out

    def _carry(self, order: Order, quantity: float, as_of: datetime) -> Order:
        """The deferred ``quantity`` of ``order`` as a child order (the bar
        backtester's naming, ``<root>~<n>``)."""
        root = self._roots.get(order.client_id, order.client_id)
        part = self._parts.get(root, 1) + 1
        self._parts[root] = part
        child = replace(order, client_id=f"{root}~{part}", quantity=quantity)
        self._roots[child.client_id] = root
        self._decided_at[child.client_id] = as_of
        return child
