"""Interval-aware backtest engine.

Iterates bars in ``[start, end]`` at a configurable ``Interval`` (1m, 5m,
15m, 1h, 4h, 1d, 1w, …). On each rebalance bar, for each strategy and each
ticker in the universe, it calls ``estimate_return``, keeps the tickers
above ``threshold`` as that strategy's ranked picks, and calls ``decide``
— always, even when the picks are empty, so exit logic in the no-picks
branch runs. The same Broker Protocol is used in production, so strategy
code is identical in both worlds.

Execution convention (no look-ahead)
------------------------------------
Signals at bar ``t`` see data up to and including bar ``t``'s close, so
orders decided at bar ``t`` are queued and fill at the **open of the next
bar** in which that ticker has a bar. When the next rebalance decides, the
fresh decisions replace the queue, with one exception: an order whose
ticker has had no bar since its decision (an equity order decided on
Friday, with a crypto bar on Saturday) stays queued unless a fresh order
names the same ticker. So a mixed-calendar universe fills an order exactly
as the single-calendar one does. Orders still queued after the last bar are
never filled. Per bar the engine:

0. applies corporate actions whose ex-date has arrived (see below), then
   settles delisted holdings (see below),
1. fills queued orders at this bar's opens (``broker.set_prices(opens)``),
2. sets the broker's prices to closes (carried forward per ticker from its
   last bar when it has no bar at this timestamp, e.g. equities on a
   crypto weekend),
3. on rebalance bars, asks strategies to ``decide`` and queues the orders,
4. marks equity at those (carried-forward) closes.

All bar prices for the universe / interval / window are loaded with one
query up front, joined to ``instruments`` for each ticker's asset class
(missing row or NULL -> ``equity``) and delisted date. A bar whose close is
NULL, NaN or not positive is skipped (logged once as
``bars_skipped_bad_close``), so the ticker's last valid mark carries
forward and the equity curve stays finite. The broker receives those asset
classes and, when filling, each fill bar's open, high, low and volume, so
its ``FillModel`` can cap participation and honour limit / stop orders and
its ``CostModel`` can charge per-asset-class fees and volume-aware
slippage.

Execution realism (BL-30, BL-31)
--------------------------------
When the broker's fill or cost model needs lagged statistics
(``broker.market_stats_spec`` is not ``None``), the same single query also
loads up to ``spec.lookback_bars`` warm-up bars per ticker before
``start`` (never iterated, never on the equity curve), and
``stonks.backtest.fills.lagged_market_stats`` computes each bar's ADV,
sigma and spread estimate from **prior** bars only (a one-bar shift), once
per run. Each fill bar hands those to the broker with its prices.

Orders are placed with their decision time (``decided_at``) for the fill
model's gap guard. Whatever the fill model defers (participation cap, zero
volume; ``broker.unfilled_quantity``) is re-queued for the ticker's next
bar as a child order ``"<client_id>~<n>"`` (distinct ids keep the broker's
idempotency and give the trade ledger one fill per child); the next
rebalance replaces it like any queued order. With the default broker
nothing is deferred and nothing below changes.

Corporate actions
-----------------
Fills and marks use **raw** prices (what the market quoted); strategies
read split/dividend-adjusted history through their bar accessors. The
universe's splits and cash dividends are loaded once per run from a
``CorporateActionsProvider`` (default: the lake's ``stock_splits`` and
``dividends`` tables). On the first bar of a ticker dated on or after an
ex-date, before that bar's fills, a split multiplies the held quantity
(and queued orders for the ticker) by its ratio and a dividend credits
``quantity x amount x (1 - dividend_withholding_rate)`` as cash; each
applied event is listed in ``BacktestReport.corporate_actions`` so equity
jumps are explainable. A ticker with no corporate-action rows behaves
exactly as before. See ``stonks.backtest.corporate_actions``.

Block scoring (REQ-LEAD-SPEED-5)
--------------------------------
A strategy that offers ``score_block`` scores every ticker on every bar of
the run in one call, made once after the bars load, through the
point-in-time view at the last bar. Each decision then reads its scores
from that block instead of calling ``estimate_return`` per ticker. The
block must give the same scores as the one-by-one path (see
``stonks.strategies.block``); a block that fails is logged and the run
scores one by one. ``BacktestConfig.block_scoring=False`` turns it off.

Construction (BL-12)
--------------------
With ``BacktestConfig.construction`` unset, each strategy decides against
the shared portfolio exactly as above. Set to a constructor name (or
:class:`~stonks.portfolio.pipeline.ConstructionSettings`), every rebalance
runs the same pipeline as the production tick
(:func:`stonks.portfolio.pipeline.build_orders`): the strategies' signals
are combined by the constructor (``strategy_weights`` in strategy order,
equal by default), diffed into orders with the no-trade buffer and passed
through every registered risk rule when ``BacktestConfig.risk`` is set, with
a ``RiskContext`` from the engine's own equity curve, daily history and
the entry date of each held position (from the broker's fills, so
``max_holding`` works in a backtest). That daily history is loaded and
sliced only when a decision reads it: for any constructor but
``single_winner``, or when a risk policy is set. The history a decision sees ends at
its bar (daily) or the day before (intraday), never later. That history is
adjusted with the vendor's ``adj_close``, which already folds in splits and
dividends after the decision, so each slice is rebased to the raw close of
its last bar (RS-15): ATRs and volatilities come out in the units of the
shares the decision trades, as if adjusted on the decision day. A rule's order
carries a date-keyed client id, so the engine adds the bar time to it: two
forced exits on one intraday day stay two orders. Strategies are keyed ``"0"``, ``"1"``, ... by
position; each decision's target book is kept in ``target_books``.

Strategy calls run inside ``strategies._common.decision_interval(interval)``,
so a strategy sees a bar of any interval only once it has closed at the
decision (RS-03): a daily bar stays hidden during its own session in an
intraday run, on 24/7 markets too.

Strategies never get the lake itself (BL-49): each decision bar hands them
a ``stonks.store.pit.PointInTimeLake`` of that bar, so every read (bars,
statements, macro, metadata, membership) stops at the decision even when a
strategy asks for more. The views of one run share a ``PitSession``.

Point-in-time membership (RS-05, P14)
-------------------------------------
With ``BacktestConfig.universe_id`` set, the engine reads that universe's
``universe_membership`` spans once and, on every decision bar, asks the
strategies (or the pipeline) only about the tickers that are members on
that day. Buys of any other ticker are dropped, and a holding that is no
longer a member is sold in full (client id ``universe:<bar>:<ticker>:sell``).
A universe ticker with no span in that universe never trades. Without a
``universe_id`` every universe ticker trades on every bar, as before.
A span whose key holds a later company's bars (a reused ticker, see
``stonks.universes.member_series``) is dropped from the membership, so
those bars never trade as the member (``BacktestConfig.reused_members``).

Delistings (P14)
----------------
A holding whose name stops trading settles for cash on the first bar after
its last bar, once the name is on or past ``instruments.delisted_date`` or
past the end of its membership with no later bar. It settles by its stored
``instruments.delisting_reason`` (REQ-DATA-ADJ-4): a merger at its deal
price, a bankruptcy at a heavy loss, any other at ``last_close x (1 +
BacktestConfig.delisting_return)`` (``BacktestConfig.delisting``,
``[backtest.delisting]``). Its queued orders are dropped, and the event is listed in
``BacktestReport.delistings`` so the trade ledger closes the lot. A name
with no such evidence keeps its last mark, as before. See
``stonks.backtest.delisting``.

One account currency (REQ-LAB-DATA-15)
--------------------------------------
The book's cash, values, fills and costs are in one currency, in its major
unit: 10,000 on a London share is 10,000 pounds, though the lake keeps its
price in pence. ``BacktestConfig.account_currency`` picks it, else the one
most of the universe trades in (:mod:`stonks.fx.account`). With shares in
other currencies:

- a bar's close is valued at that day's rate, and a fill at a bar's open at
  the rate of the day before, the last one known then (P12);
- an order waits priced in the share's own currency, so a limit stays where
  the market sees it, and fees are worked out there too. The conversion is
  charged each way (``CostModelSettings.conversion``);
- what a position cost follows the currency (``PositionEntry.converted``), so
  a currency move alone never reaches a stop;
- a share with no rate, or one too old, is not bought, as in a live book
  (:func:`stonks.portfolio.pipeline.drop_unrated`). It can still be sold.

Short selling (roadmap 16.1)
----------------------------
Off by default. With ``BacktestConfig.allow_short`` (and a broker built
with ``allow_short`` and a margin model that allows shorts; the two must
agree) the engine:

- splits every order at zero when it fills
  (:func:`stonks.execution.orders.classify` against the position then), so
  the broker sees one close or one open per order;
- keeps only the closing legs of strategies without ``supports_short``, and
  passes negative scores of strategies that support shorts to the
  construction pipeline, or to the strategy's own ``decide`` as picks
  (``|score| > threshold``);
- calls ``broker.accrue`` on every bar after the closes are set (borrow
  fees and debit interest; a no-op without shorts or debit cash, so it runs
  for every book);
- after each bar's decisions, checks the margin model: a maintenance
  breach queues forced closes (``margin:<bar>:<ticker>:cover|sell``, most
  losing positions first), and a short whose borrow was recalled queues a
  forced cover (``recall:<bar>:<ticker>:cover``). They replace any other
  order queued for the ticker, fill at the next open, and are listed in
  ``forced_orders``;
- covers shorts of tickers that leave a point-in-time universe.

Money added on the way (REQ-LEAD-SIM-4)
----------------------------------------
``BacktestConfig.deposits`` adds cash to the book on set days, as a regular
investing plan does. An amount arrives at the close of the first bar on or
after its day, after that bar's marks and before its decision, so the
strategy invests it from the next open. Money put in is no return: the
report's ``equity_curve`` (and every figure worked out from it, the risk
context's drawdown included) follows the growth of the first bar's value
with each deposit taken out, ``value_curve`` holds what the book was worth,
and ``deposits`` lists what arrived.

Lots (roadmap 23.1)
-------------------
``BacktestConfig.lots`` (``[backtest.lots]``) sizes every decision's orders
to tradable lots with :class:`~stonks.portfolio.lots.LotRule`: inside the
construction pipeline when it runs, else right after the strategies decide
(and after the membership rules). The default profile, ``fractional``,
changes nothing. Either way the report's ``lots``
(:class:`~stonks.portfolio.lots.LotReport`) counts the orders rounded and
skipped, the weight lost to rounding, and the minimum capital measured
against whole shares.

Time split (REQ-LEAD-SPEED-6)
-----------------------------
``BacktestReport.timing`` holds the seconds of the run by part: reading the
lake, scoring, building orders, filling and reporting, with the rest as
``other`` (``stonks.core.timing``). A lake read made while a strategy scores
counts as reading.

Annualization
-------------
Sharpe uses ``periods_per_year(interval, asset_classes)`` over the asset
classes of the tickers that actually have bars in the window (a universe
ticker with no bars adds no equity-curve points). A mixed universe uses the
densest calendar present, since equity is marked on the union of bar
timestamps; see ``stonks.backtest.calendar``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import pandas as pd

from stonks.backtest.calendar import calendar_for_universe
from stonks.backtest.corporate_actions import (
    CorporateActionRecord,
    CorporateActionSchedule,
    adjust_orders_for_split,
    apply_to_portfolio,
)
from stonks.backtest.delisting import (
    DELISTING_CAUSES,
    DelistingCause,
    DelistingReason,
    DelistingRecord,
    DelistingSettings,
)
from stonks.backtest.fills import (
    MarketStats,
    MarketStatsSpec,
    lagged_market_stats,
    market_stats_from_row,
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
from stonks.core.corporate_actions import CorporateActionsProvider, Dividend, Split
from stonks.core.entries import OpenLots, naive_utc
from stonks.core.interval import Interval
from stonks.core.progress import plan, step
from stonks.core.protocols import Strategy
from stonks.core.timeutil import as_datetime, day_end, day_start
from stonks.core.timing import begin, measure, timed
from stonks.core.types import AssetClass, Order
from stonks.execution.orders import SideToken, classify, classify_all
from stonks.features.price_adjustment import volume_against_price
from stonks.fx.account import AccountMoney, load_account_money
from stonks.logging import get_logger
from stonks.portfolio.lots import LotResult, LotSettings, LotStats
from stonks.portfolio.unscored import hold_decided, unscored_holdings
from stonks.store.bars import bars_relation
from stonks.store.corporate_actions import LakeCorporateActions, dividends_in_major
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.strategies.soft_fail import ScoreFailure, TickerScorer

if TYPE_CHECKING:
    # The pipeline imports ``stonks.config``, which imports the lab and so
    # this module: it is imported where it runs, never at import time.
    from stonks.config import RiskPolicy
    from stonks.fx.book import BookFx
    from stonks.portfolio.base import TargetBook
    from stonks.portfolio.pipeline import ConstructionSettings
    from stonks.strategies.block import BlockLookup
    from stonks.universes.member_series import ReusedSpan

_log = get_logger("stonks.backtest.engine")

#: A backtest's progress steps (docs/design/live-progress.md, 4.2): the
#: bar loop is nearly all of its time.
_BACKTEST_STEPS = [
    ("load", "Loading data", 1),
    ("simulate", "Simulating", 8),
    ("metrics", "Computing metrics", 1),
]


@dataclass
class _Loop:
    """What the bar loop hands to the report."""

    equity_dates: list[datetime]
    equity_curve: list[float]
    applied: list[Any]
    exposure: list[Any]
    #: What the book was worth, deposits in (``None``: no deposit).
    values: list[float] | None = None
    deposits: list[tuple[datetime, float]] = field(default_factory=list[tuple[datetime, float]])


def _bar_unit(interval: Interval) -> str:
    """What one simulated bar is called on the progress line."""
    return "bar" if interval.is_intraday else "day"


@dataclass(frozen=True)
class BacktestConfig:
    start: date | datetime
    end: date | datetime
    universe: Sequence[str]
    interval: Interval = Interval.DAY_1
    threshold: float = 0.0
    #: Rebalance every N bars (at the configured interval). 1 = every bar.
    rebalance_every_bars: int = 1
    #: Fraction of each cash dividend withheld as tax (0 = credit in full).
    dividend_withholding_rate: float = 0.0
    #: ``None``: each strategy decides alone (see the module doc). A
    #: constructor name or settings: the production construction pipeline.
    construction: str | ConstructionSettings | None = None
    #: Capital share per strategy, in strategy order (``None`` = equal).
    strategy_weights: Sequence[float] | None = None
    #: The risk policy the pipeline applies (``None`` = no risk layer).
    risk: RiskPolicy | None = None
    #: Daily bars of history a pipeline decision may read.
    history_bars: int = 260
    #: Stored universe whose membership spans gate trading (see the module
    #: doc); ``None`` trades every universe ticker on every bar.
    universe_id: str | None = None
    #: Member spans of ``universe_id`` whose key holds a later company's
    #: bars (``universes.member_series``), dropped from the membership.
    #: ``None``: the engine finds them in the lake; the lab finds them once
    #: per run and passes them here.
    reused_members: tuple[ReusedSpan, ...] | None = None
    #: The book may hold short positions (see the module doc). The broker
    #: must allow shorts too.
    allow_short: bool = False
    #: ``[backtest.lots]``: round order sizes to lots (``None``: fractional).
    lots: LotSettings | None = None
    #: ``[backtest.delisting] return``: a delisted holding settles at its last
    #: close times ``1 + delisting_return`` (P14, see the module doc).
    delisting_return: float = 0.0
    #: ``[backtest.delisting]``: settle a delisted holding by its stored
    #: reason (REQ-DATA-ADJ-4). ``None``: every reason settles at
    #: ``delisting_return``, except a merger with a deal price and a
    #: bankruptcy, which take the defaults of :class:`DelistingSettings`.
    delisting: DelistingSettings | None = None
    #: The names a strategy's ``lake.bar_tickers`` lists (a cross-sectional
    #: strategy's universe when its ``universe`` param is empty). ``None``:
    #: every name in the lake. The lab passes its run's data tickers, the
    #: names a worker snapshot holds (RS-01), so a run never ranks or scans
    #: the whole store (P49).
    listed_tickers: tuple[str, ...] | None = None
    #: Score a strategy that offers ``score_block`` in one call per run
    #: (REQ-LEAD-SPEED-5, ``strategies/block.py``). ``False`` scores one
    #: ticker and one bar at a time, the path the block is proven against.
    block_scoring: bool = True
    #: The one currency the book is kept in (ISO code, see the module doc).
    #: ``None``: the one most of the universe trades in.
    account_currency: str | None = None
    #: ``(day, amount)`` of cash added to the book on the way, in the
    #: account's currency (see the module doc).
    deposits: tuple[tuple[date, float], ...] = ()

    def __post_init__(self) -> None:
        if any(not (math.isfinite(amount) and amount > 0) for _, amount in self.deposits):
            raise ValueError("every deposit must be more than zero")
        if not 0.0 <= self.dividend_withholding_rate <= 1.0:
            raise ValueError(
                f"dividend_withholding_rate must be in [0, 1], got {self.dividend_withholding_rate}"
            )
        if self.delisting_return < -1.0:
            raise ValueError(f"delisting_return must be >= -1, got {self.delisting_return}")
        if isinstance(self.construction, str):
            from stonks.portfolio.pipeline import ConstructionSettings

            object.__setattr__(self, "construction", ConstructionSettings(method=self.construction))

    @property
    def construction_settings(self) -> ConstructionSettings | None:
        # normalised to settings in __post_init__
        return self.construction  # type: ignore[return-value]


@dataclass(frozen=True)
class _Bar:
    """One bar, priced in the share's own currency, in its major unit."""

    open: float | None
    close: float
    #: Units traded in the bar; ``None`` when the vendor gave no volume.
    volume: float | None = None
    high: float | None = None
    low: float | None = None
    #: Lagged statistics for fills in this bar (only when a model needs them).
    stats: MarketStats | None = None


@dataclass
class Activity:
    """What the strategies did in one run, for the no-trade reason
    (``stonks.backtest.no_trades``): decisions taken, decisions with at
    least one signal, signals in all, and orders placed."""

    decisions: int = 0
    signal_days: int = 0
    signals: int = 0
    orders: int = 0


class Backtester:
    def __init__(
        self,
        strategies: Sequence[Strategy],
        broker: SimulatedBroker,
        lake: DuckDBLake,
        config: BacktestConfig,
        corporate_actions: CorporateActionsProvider | None = None,
    ) -> None:
        self._strategies = list(strategies)
        #: One per strategy: a ticker it raises on is logged and skipped.
        self._scorers = [TickerScorer(s) for s in self._strategies]
        #: One per strategy: its block of scores for the run, or ``None``.
        self._blocks: list[BlockLookup | None] = []
        self._broker = broker
        self._lake = lake
        self._config = config
        #: The book's currency and what turns quotes into it, set per run.
        self.money = AccountMoney(config.account_currency, interval=config.interval)
        self._corporate_actions = corporate_actions or LakeCorporateActions(lake)
        # order bookkeeping for one run: decision time per client id, and
        # the root id / part count of carried remainders
        self._decided_at: dict[str, datetime] = {}
        self._roots: dict[str, str] = {}
        self._parts: dict[str, int] = {}
        # construction-pipeline state for one run (see the module doc)
        self._asset_classes: dict[str, AssetClass] = {}
        self._history: dict[str, pd.DataFrame] = {}
        self._equity: list[tuple[datetime, float]] = []
        self._attribution: dict[str, dict[str, float]] = {}
        self._fill_owner: dict[str, tuple[int, str]] = {}
        self._fill_seq = 0
        #: What the book paid for each open position, at the real fills.
        self._open_lots = OpenLots()
        self._membership: MemberSpans | None = None
        self._raw_closes: dict[str, dict[date, float]] = {}
        # P14: each ticker's ``instruments.delisted_date`` and the tickers
        # already settled as delisted in this run
        self._delisted_on: dict[str, date] = {}
        #: Why each delisted name delisted, and its deal price (REQ-DATA-ADJ-4).
        self._delisting_cause: dict[str, tuple[DelistingCause | None, float | None]] = {}
        self._delisted: set[str] = set()
        #: Holdings settled because their name delisted, in order.
        self.delistings: list[DelistingRecord] = []
        # BL-49: strategies read the lake through a point-in-time view of
        # the current decision bar; the views of one run share a session.
        self._pit = PitSession(lake, listed=config.listed_tickers, traded=config.universe)
        #: Typed ``Any``: strategies take it where they take a lake.
        self._view: Any = None
        #: The target book of every pipeline decision, by bar.
        self.target_books: dict[datetime, TargetBook] = {}
        #: The close each order was decided at, by client id (TCA, BL-32:
        #: ``stonks.production.tca.backtest_shortfalls`` prices the fills
        #: against it exactly as live orders are priced).
        self.decision_prices: dict[str, float] = {}
        #: Orders the engine forced (margin calls, borrow recalls), in order.
        self.forced_orders: list[Order] = []
        lots = config.lots or LotSettings()
        self._lot_rule = lots.rule()
        self._lot_stats = LotStats(lots)
        self._pipeline_lots: LotResult | None = None
        #: The day being decided and the day decided before it.
        self._decided_day: date | None = None
        self._decided_before: date | None = None
        #: Decisions, signals and orders of the last :meth:`run`.
        self.activity = Activity()

    def run(self) -> BacktestReport:
        with measure() as clock:
            report = self._run()
        return replace(report, timing=clock.split())

    def _run(self) -> BacktestReport:
        self._decided_at, self._roots, self._parts = {}, {}, {}
        self.activity = Activity()
        self._scorers = [TickerScorer(s) for s in self._strategies]
        self._equity, self._attribution, self._fill_owner, self._fill_seq = [], {}, {}, 0
        self._open_lots = OpenLots()
        self._decided_day = self._decided_before = None
        self._pit = PitSession(
            self._lake, listed=self._config.listed_tickers, traded=self._config.universe
        )
        self.target_books = {}
        self.decision_prices = {}
        self.forced_orders = []
        self.delistings, self._delisted = [], set()
        self._lot_stats = LotStats(self._config.lots or LotSettings())
        broker_short = bool(getattr(self._broker, "allow_short", False))
        if broker_short != self._config.allow_short:
            raise ValueError(
                "BacktestConfig.allow_short and the broker's allow_short must agree "
                f"(config {self._config.allow_short}, broker {broker_short})"
            )
        accrue = getattr(self._broker, "accrue", None)
        spec = getattr(self._broker, "market_stats_spec", None)
        plan(_BACKTEST_STEPS)
        with step("load", "Loading data", weight=1):
            self.money = load_account_money(
                self._lake,
                self._config.universe,
                currency=self._config.account_currency,
                end=self._config.end,
                interval=self._config.interval,
            )
            bars_by_ts, asset_classes = self._load_bars(spec)
            self._asset_classes = asset_classes
            self._history = self._load_history(bars_by_ts)
            self._broker.set_asset_classes(asset_classes)
            self._membership = self._load_membership()
            self._blocks = self._load_blocks(list(bars_by_ts))
        with step(
            "simulate",
            "Simulating",
            total=len(bars_by_ts),
            unit=_bar_unit(self._config.interval),
            weight=8,
        ) as simulating:
            loop = self._simulate(bars_by_ts, accrue, simulating)
        for scorer in self._scorers:
            scorer.log_summary()
        with step("metrics", "Computing metrics", weight=1):
            return self._report(loop, asset_classes)

    def _simulate(
        self,
        bars_by_ts: Mapping[datetime, Any],
        accrue: Any,
        simulating: Any,
    ) -> _Loop:
        """The bar loop of :meth:`run`, one progress unit per bar."""
        set_interval = getattr(self._broker, "set_interval", None)
        if callable(set_interval):
            set_interval(self._config.interval)
        with timed("reading"):
            actions = dividends_in_major(
                self._lake, self._corporate_actions.load(list(self._config.universe))
            )
        schedule = CorporateActionSchedule(actions)
        applied: list[CorporateActionRecord] = []
        equity_dates: list[datetime] = []
        equity_curve: list[float] = []
        last_close: dict[str, float] = {}
        pending: list[Order] = []
        exposure: list[ExposurePoint] = []
        last_bar: dict[str, datetime] = {}
        for as_of, bars in bars_by_ts.items():
            for ticker in bars:
                last_bar[ticker] = as_of

        waiting = sorted(self._config.deposits, reverse=True)
        deposits: list[tuple[datetime, float]] = []
        values: list[float] = []
        bars_since_rebalance: int | None = None
        for as_of, bars in bars_by_ts.items():
            # a cancel (or the job memory guard) stops the run here, within
            # one bar (the 2026-12-08 incident: nothing could stop it)
            checkpoint()
            # 0. financing for the nights since the last bar, before this bar's
            #    events and fills change the book: whoever held overnight pays
            #    (BE-29), at the last marks
            if callable(accrue):
                accrue(as_of)

            # 0b. corporate actions going ex on this bar, before its fills
            pending = self._apply_corporate_actions(schedule, bars, as_of, pending, applied)

            # 0c. holdings whose name delisted settle for cash (P14)
            pending = self._settle_delisted(as_of, last_bar, last_close, pending)

            # 1. fill orders queued on a previous bar at this bar's open
            if pending:
                pending = self._fill_pending(pending, bars, as_of)

            # 2. mark-to-market prices: this bar's closes, carried forward
            for ticker, bar in bars.items():
                last_close[ticker] = bar.close
            marks = self._in_account(last_close, as_of)
            self._broker.set_prices(marks, as_of=as_of)

            # 2b. money added to the book by now, for this bar's decision
            added = 0.0
            while waiting and waiting[-1][0] <= as_of.date():
                added += waiting.pop()[1]
            if added:
                self._broker.fetch_portfolio().cash += added
                deposits.append((as_of, added))

            # 3. rebalance cadence — counted in bars, not calendar days, so
            # this is identical for daily and intraday intervals.
            if (
                bars_since_rebalance is None
                or bars_since_rebalance >= self._config.rebalance_every_bars
            ):
                pending = self._replace_queue(
                    pending, self._decide(as_of, marks, last_close), as_of
                )
                for order in pending:
                    if order.ticker in marks:
                        self.decision_prices.setdefault(order.client_id, marks[order.ticker])
                bars_since_rebalance = 1
            else:
                bars_since_rebalance += 1
            if self._config.allow_short:
                pending = self._force_closes(pending, as_of, marks)

            # 4. equity at close
            portfolio = self._broker.fetch_portfolio()
            equity_dates.append(as_of)
            value = portfolio.total_value(marks)
            if values and values[-1] > 0 and deposits:
                # money put in is no return
                equity_curve.append(equity_curve[-1] * (value - added) / values[-1])
            else:
                equity_curve.append(value)
            values.append(value)
            self._equity.append((as_of, equity_curve[-1]))
            if self._config.allow_short:
                exposure.append(ExposurePoint.of(as_of, portfolio, marks, value))
            simulating.advance()

        if pending:
            _log.debug("unfilled_orders_at_end", count=len(pending))
        return _Loop(
            equity_dates,
            equity_curve,
            applied,
            exposure,
            values=values if deposits else None,
            deposits=deposits,
        )

    @timed("reporting")
    def _report(self, loop: _Loop, asset_classes: dict[str, Any]) -> BacktestReport:
        equity_dates, equity_curve = loop.equity_dates, loop.equity_curve
        applied, exposure = loop.applied, loop.exposure
        strategy_id = ",".join(s.id for s in self._strategies) or "empty"
        report = compute_report(
            strategy_id,
            equity_dates,
            equity_curve,
            periods_per_year=periods_per_year(self._config.interval, set(asset_classes.values())),
            corporate_actions=applied,
            sessions_per_year=calendar_for_universe(set(asset_classes.values())).sessions_per_year,
        )
        report = replace(
            report,
            lots=self._lot_stats.report(),
            delistings=tuple(self.delistings),
            currency=self.money.label,
            converted_from=tuple(sorted({self.money.foreign[t] for t in self._priced_foreign()})),
            value_curve=loop.values,
            deposits=tuple(loop.deposits),
        )
        if not self._config.allow_short:
            return report
        return replace(
            report,
            short_book=ShortBookReport(
                financing=tuple(getattr(self._broker, "financing", ())),
                forced_orders=tuple(self.forced_orders),
                exposure=tuple(exposure),
            ),
        )

    # ---- internals ----------------------------------------------------------

    def _priced_foreign(self) -> set[str]:
        """The tickers with bars that trade in another currency."""
        return set(self.money.foreign) & set(self._asset_classes)

    def _in_account(self, closes: Mapping[str, float], as_of: datetime) -> dict[str, float]:
        """``closes`` in the account's currency at this bar's close. A ticker
        with no rate yet has no price: it cannot be held (see the module
        doc)."""
        fx = self.money.at_close(as_of)
        if fx is None:
            return dict(closes)
        out: dict[str, float] = {}
        for ticker, price in closes.items():
            rate = fx.rate(ticker) if ticker in self.money.foreign else 1.0
            if rate is not None:
                out[ticker] = price * rate
        return out

    @timed("reading")
    def _load_bars(
        self, spec: MarketStatsSpec | None = None
    ) -> tuple[dict[datetime, dict[str, _Bar]], dict[str, AssetClass]]:
        """All bars for the universe / interval / window, keyed by timestamp
        (ascending) then ticker, plus the asset class of every ticker that
        has bars (from ``instruments``; no row or NULL means equity). One
        query for the whole run. With a ``spec`` the query also returns up
        to ``spec.lookback_bars`` warm-up bars per ticker before the window,
        used only to compute each bar's lagged ``MarketStats``."""
        start_ts, end_ts = _to_window_bounds(self._config.start, self._config.end)
        universe = list(self._config.universe)
        interval = self._config.interval.code
        if spec is None:
            df = self._lake.sql(
                f"""
                SELECT {_BAR_COLUMNS}, TRUE AS in_window
                  FROM {bars_relation(self._lake, universe, interval)} b
                  LEFT JOIN instruments i ON i.id = b.ticker
                 WHERE b.ticker = ANY(?) AND b.interval = ?
                   AND b.timestamp BETWEEN ? AND ?
                 ORDER BY b.timestamp, b.ticker
                """,
                [universe, interval, start_ts, end_ts],
            )
        else:
            df = self._lake.sql(
                f"""
                SELECT {_BAR_COLUMNS}, b.timestamp >= ? AS in_window
                  FROM {bars_relation(self._lake, universe, interval)} b
                  LEFT JOIN instruments i ON i.id = b.ticker
                 WHERE b.ticker = ANY(?) AND b.interval = ? AND b.timestamp <= ?
                QUALIFY b.timestamp >= ?
                     OR ROW_NUMBER() OVER (
                            PARTITION BY b.ticker, b.timestamp >= ?
                            ORDER BY b.timestamp DESC
                        ) <= ?
                 ORDER BY b.timestamp, b.ticker
                """,
                [start_ts, universe, interval, end_ts, start_ts, start_ts, spec.lookback_bars],
            )
        stats = None
        if spec is not None and not df.empty:
            frame = lagged_market_stats(df, spec)
            stats = zip(
                frame["adv"].to_numpy(),
                frame["sigma_daily"].to_numpy(),
                frame["half_spread_bps"].to_numpy(),
                strict=True,
            )
        out: dict[datetime, dict[str, _Bar]] = {}
        asset_classes: dict[str, AssetClass] = {}
        self._delisted_on = {}
        self._delisting_cause = {}
        bad_closes = 0
        row: Any
        for row in df.itertuples(index=False):
            row_stats = next(stats) if stats is not None else None
            if not row.in_window:
                continue
            if row.delisted_date is not None and not pd.isna(row.delisted_date):
                self._delisted_on[row.ticker] = _as_date(row.delisted_date)
            cause = getattr(row, "delisting_reason", None)
            if isinstance(cause, str) and cause in DELISTING_CAUSES:
                deal = getattr(row, "delisting_price", None)
                self._delisting_cause[row.ticker] = (
                    cast("DelistingCause", cause),
                    _float(deal, self.money.units.scale(row.ticker)) if deal is not None else None,
                )
            if pd.isna(row.close) or row.close <= 0:
                # a bad close would turn the equity curve to NaN: skip the
                # bar, so the ticker's last valid mark carries forward
                bad_closes += 1
                continue
            asset_classes[row.ticker] = row.asset_class
            unit = self.money.units.scale(row.ticker)
            out.setdefault(as_datetime(row.timestamp), {})[row.ticker] = _Bar(
                open=_float(row.open, unit),
                close=float(row.close) * unit,
                volume=_float(row.volume),
                high=_float(row.high, unit),
                low=_float(row.low, unit),
                stats=None if row_stats is None else market_stats_from_row(*row_stats),
            )
        if bad_closes:
            _log.warning("bars_skipped_bad_close", count=bad_closes)
        return out, asset_classes

    def _apply_corporate_actions(
        self,
        schedule: CorporateActionSchedule,
        bars: dict[str, _Bar],
        as_of: datetime,
        pending: list[Order],
        applied: list[CorporateActionRecord],
    ) -> list[Order]:
        """Apply every event due for a ticker with a bar at ``as_of`` to the
        broker's portfolio (and splits to queued orders); returns the
        possibly re-sized queue and appends applied events to ``applied``."""
        bar_date = as_of.date()
        portfolio = self._broker.fetch_portfolio()
        fx = self.money.at_open(as_of)
        for ticker in bars:
            for action in schedule.due(ticker, bar_date):
                if isinstance(action, Split):
                    pending = adjust_orders_for_split(pending, action)
                    self._open_lots.split(ticker, action.ratio)
                    rescale = getattr(self._broker, "rescale_cost", None)
                    if callable(rescale):
                        rescale(ticker, action.ratio)
                elif isinstance(action, Dividend) and ticker in self.money.foreign and fx:
                    rate = fx.rate(ticker)
                    if rate is None:  # no rate, so nothing is held either
                        continue
                    action = replace(action, amount=action.amount * rate)
                record = apply_to_portfolio(
                    portfolio,
                    action,
                    as_of,
                    withholding_rate=self._config.dividend_withholding_rate,
                )
                if record is not None:
                    _log.debug(
                        "corporate_action_applied",
                        ticker=ticker,
                        kind=record.kind,
                        value=record.value,
                        cash_delta=record.cash_delta,
                    )
                    applied.append(record)
        return pending

    def _replace_queue(
        self, queued: list[Order], decided: list[Order], as_of: datetime
    ) -> list[Order]:
        """The queue after a rebalance: the fresh decisions, plus every
        queued order that never had a bar to fill in (a weekday order on a
        crypto weekend bar), unless a fresh order names its ticker. A
        carried remainder had its bar and is replaced as before."""
        fresh = {order.ticker for order in decided}
        members = self._members_on(as_of)
        positions = self._broker.fetch_portfolio().positions
        kept = [
            order
            for order in queued
            if order.ticker not in fresh
            and order.client_id not in self._roots
            and order.ticker not in self._delisted
            and not (
                members is not None
                and order.ticker not in members
                and order.side == "buy"
                and positions.get(order.ticker, 0.0) >= 0
            )
        ]
        decided_at = {
            order.client_id: self._decided_at[order.client_id]
            for order in kept
            if order.client_id in self._decided_at
        }
        decided_at.update({order.client_id: as_of for order in decided})
        self._decided_at = decided_at
        return kept + [order for order in decided if order.ticker not in self._delisted]

    def _settle_delisted(
        self,
        as_of: datetime,
        last_bar: Mapping[str, datetime],
        last_close: dict[str, float],
        pending: list[Order],
    ) -> list[Order]:
        """Settle every holding whose name delisted before this bar for cash
        at its last close (P14, see ``stonks.backtest.delisting``). Drop its
        queued orders and return the rest."""
        portfolio = self._broker.fetch_portfolio()
        for ticker, quantity in sorted(portfolio.positions.items()):
            if ticker in self._delisted or quantity == 0 or ticker not in last_close:
                continue
            last = last_bar.get(ticker)
            if last is None or as_of <= last:
                continue
            reason = self._delisting_reason(ticker, as_of)
            if reason is None:
                continue
            close = last_close.pop(ticker)
            cause, deal = self._delisting_cause.get(ticker, (None, None))
            policy = self._config.delisting or DelistingSettings.model_validate(
                {"return": self._config.delisting_return}
            )
            price, applied = policy.settle_price(close, cause, deal)
            fx = self.money.at_open(as_of)
            rate = fx.rate(ticker) if fx is not None and ticker in self.money.foreign else None
            if rate is not None:
                price, close = price * rate, close * rate
            dropped = tuple(o.client_id for o in pending if o.ticker == ticker)
            pending = [o for o in pending if o.ticker != ticker]
            del portfolio.positions[ticker]
            self._open_lots.drop(ticker)
            portfolio.cash += quantity * price
            self._delisted.add(ticker)
            _log.info(
                "holding_delisted",
                ticker=ticker,
                bar=as_of.isoformat(),
                quantity=quantity,
                price=price,
                reason=reason,
            )
            self.delistings.append(
                DelistingRecord(
                    timestamp=as_of,
                    ticker=ticker,
                    quantity=quantity,
                    last_close=close,
                    delisting_return=applied,
                    price=price,
                    cash_delta=quantity * price,
                    reason=reason,
                    cause=cause,
                    dropped_orders=dropped,
                )
            )
        return pending

    def _delisting_reason(self, ticker: str, as_of: datetime) -> DelistingReason | None:
        """Why ``ticker`` counts as delisted at ``as_of`` (the caller knows
        it has had no bar since its last one), or ``None``."""
        day = as_of.date()
        delisted_on = self._delisted_on.get(ticker)
        if delisted_on is not None and day >= delisted_on:
            return "delisted_date"
        spans = (self._membership or {}).get(ticker)
        if not spans:
            return None
        member = any(start <= day and (end is None or day < end) for start, end in spans)
        ended = any(end is not None and end <= day for _, end in spans)
        return "membership" if ended and not member else None

    @timed("filling")
    def _fill_pending(
        self, pending: list[Order], bars: dict[str, _Bar], as_of: datetime
    ) -> list[Order]:
        """Fill queued orders whose ticker has an open at this bar; return
        the orders still waiting for their ticker's next bar, plus the
        remainders the fill model deferred.

        The broker sees this (fill) bar's volume, high and low. That is not
        look-ahead: they only price and bound the execution of a fill that
        happens inside this bar, and no strategy decision ever reads them.
        The ``MarketStats`` it sees come from earlier bars only."""
        opens = {t: b.open for t, b in bars.items() if b.open is not None and b.open > 0}
        fx = self.money.at_open(as_of)
        rates: dict[str, float] = {}
        if fx is not None:
            rates = {t: r for t in self.money.foreign if (r := fx.rate(t)) is not None}
            opens = {t: p for t, p in opens.items() if t in rates or t not in self.money.foreign}
        volumes = {t: v for t in opens if (v := bars[t].volume) is not None}
        highs = {t: h for t in opens if (h := bars[t].high) is not None}
        lows = {t: lo for t in opens if (lo := bars[t].low) is not None}
        stats = {t: s for t in opens if (s := bars[t].stats) is not None}
        in_book: dict[str, Any] = {}  # a broker that never converts need not know of rates
        if rates:
            opens, highs, lows = (
                {t: p * rates.get(t, 1.0) for t, p in side.items()} for side in (opens, highs, lows)
            )
            in_book["rates"] = rates
        self._broker.set_prices(
            opens, as_of=as_of, volumes=volumes, highs=highs, lows=lows, stats=stats, **in_book
        )
        from stonks.portfolio.pipeline import scale_order

        waiting: list[Order] = []
        for order in self._legs(pending):
            if order.ticker not in opens:
                waiting.append(order)
                continue
            rate = rates.get(order.ticker, 1.0)
            fill = self._broker.place_order(
                order if rate == 1.0 else scale_order(order, rate),
                decided_at=self._decided_at.get(order.client_id),
            )
            if fill is not None:
                self._open_lots.fill(  # in the share's own currency
                    fill.ticker, fill.signed_quantity, fill.price / rate, naive_utc(fill.filled_at)
                )
            if fill is not None and order.strategy_id is not None:
                self._fill_seq += 1
                self._fill_owner[order.ticker] = (self._fill_seq, order.strategy_id)
            rest = self._broker.unfilled_quantity(order.client_id)
            if rest > 0:
                waiting.append(self._carry(order, rest, as_of))
        return waiting

    def _legs(self, pending: list[Order]) -> list[Order]:
        """``pending`` as placed: unchanged in a long-only run; split at zero
        against the position now in a run that allows shorts (a leg keeps
        its root's decision time)."""
        if not self._config.allow_short:
            return pending
        # one running position map for every pending order (BE-13)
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

    def _force_closes(
        self, pending: list[Order], as_of: datetime, marks: Mapping[str, float]
    ) -> list[Order]:
        """Queue the margin-call closes and recall covers (see the module
        doc); they replace other orders queued for their tickers."""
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
            return pending
        for order in forced.values():
            self._decided_at[order.client_id] = as_of
            if order.ticker in marks:
                self.decision_prices.setdefault(order.client_id, marks[order.ticker])
        self.forced_orders.extend(forced.values())
        return [o for o in pending if o.ticker not in forced] + list(forced.values())

    def _carry(self, order: Order, quantity: float, as_of: datetime) -> Order:
        """The deferred ``quantity`` of ``order`` as a new child order."""
        root = self._roots.get(order.client_id, order.client_id)
        part = self._parts.get(root, 1) + 1
        self._parts[root] = part
        child = replace(order, client_id=f"{root}~{part}", quantity=quantity)
        self._roots[child.client_id] = root
        self._decided_at[child.client_id] = as_of
        return child

    @timed("orders")
    def _decide(
        self, as_of: datetime, prices: dict[str, float], native: Mapping[str, float]
    ) -> list[Order]:
        # RS-03: strategies see a bar only once it has closed at this
        # decision, so they must know the decision bar's length.
        from stonks.strategies._common import decision_interval

        with decision_interval(self._config.interval):
            return self._decide_at(as_of, prices, native)

    def _decide_at(
        self, as_of: datetime, prices: dict[str, float], native: Mapping[str, float]
    ) -> list[Order]:
        """This bar's orders, priced in each share's own currency. ``prices``
        are the marks in the account's, ``native`` the same closes in the
        share's."""
        # kept until the next decision: wrappers recall it in ``decide``
        self._view = self._pit.at(as_of, decision_interval=self._config.interval)
        members = self._members_on(as_of)
        tradable = [t for t in self._config.universe if members is None or t in members]
        portfolio = self._broker.fetch_portfolio()
        # stops count from the price of the real buy, as in production
        scales = self.money.units.scales
        portfolio.entries = self._open_lots.entries(portfolio.positions, scales)
        portfolio.price_units = scales
        if as_of.date() != self._decided_day:
            self._decided_before, self._decided_day = self._decided_day, as_of.date()
        portfolio.last_decided = self._decided_before
        fx = self.money.at_close(as_of)
        if self._config.construction_settings is not None:
            self._pipeline_lots = None
            orders = self._decide_with_pipeline(as_of, prices, native, tradable, fx)
            lots = self._pipeline_lots
            if members is not None:
                orders = self._enforce_membership(orders, members, as_of)
        else:
            if fx is not None:
                rate = {t: fx.rate(t) or 1.0 for t in self.money.foreign}
                portfolio.entries = {
                    t: e.converted(rate.get(t, 1.0)) for t, e in portfolio.entries.items()
                }
                portfolio.price_units = {
                    t: scales.get(t, 1.0) * rate.get(t, 1.0) for t in self._config.universe
                }
            orders = self._decide_per_strategy(as_of, prices, tradable)
            if members is not None:
                orders = self._enforce_membership(orders, members, as_of)
            lots = self._lot_rule.size(orders, portfolio.positions, prices, self._asset_classes)
            orders = lots.orders
            if fx is not None:
                from stonks.portfolio.pipeline import drop_unrated, orders_to_native

                kept, _, _ = drop_unrated(orders, self._account_view(fx), portfolio)
                orders = orders_to_native(kept, self._account_view(fx))
        self.activity.decisions += 1
        self.activity.orders += len(orders)
        if lots is not None:
            self._lot_stats.record(
                lots.requested,
                lots,
                portfolio.positions,
                self._asset_classes,
                portfolio.total_value(prices),
            )
        return orders

    # ---- point-in-time membership (RS-05) -------------------------------------

    @timed("reading")
    def _load_membership(self) -> MemberSpans | None:
        """``ticker -> [(start, end)]`` spans of ``config.universe_id`` for
        the universe tickers (``stonks.backtest.membership``); ``None`` when
        no universe id is set."""
        return load_membership(
            self._lake,
            self._config.universe_id,
            self._config.universe,
            self._config.end,
            self._config.reused_members,
        )

    def _members_on(self, as_of: datetime) -> set[str] | None:
        return members_on(self._membership, as_of)

    def _enforce_membership(
        self, orders: list[Order], members: set[str], as_of: datetime
    ) -> list[Order]:
        """Drop buys of non-members and sell every holding that left (and
        cover every short that left, in a run that allows shorts)."""
        return enforce_membership(
            orders,
            members,
            as_of,
            self._broker.fetch_portfolio().positions,
            allow_short=self._config.allow_short,
        )

    def _decide_per_strategy(
        self, as_of: datetime, prices: dict[str, float], tradable: Sequence[str]
    ) -> list[Order]:
        """Picks and orders are keyed by the strategy's *position* in the
        engine, not its class-level ``id``, so two instances of one class
        (different params) keep separate picks; each order's ``client_id``
        is prefixed with ``"<index>:"`` so the broker's idempotency check
        can't drop one instance's order as a duplicate of the other's."""
        picks_by_strategy: list[list[tuple[float, str]]] = [[] for _ in self._strategies]
        scoring = begin("scoring")
        failures: list[ScoreFailure | None] = []
        threshold = self._config.threshold
        for index, strategy in enumerate(self._strategies):
            scorer = self._scorers[index]
            scorer.start_pass()
            shorts = self._config.allow_short and getattr(strategy, "supports_short", False)
            for ticker in tradable:
                r = self._estimate(index, ticker, as_of)
                if r is not None and (r > threshold or (shorts and r < -threshold)):
                    picks_by_strategy[index].append((r, ticker))
            scorer.raise_if_never_scored()
            failures.append(scorer.pass_failure(tradable))
        scoring.end()
        self._count_signals(sum(len(picks) for picks in picks_by_strategy))

        portfolio = self._broker.fetch_portfolio()
        # BE-13: each strategy's orders are classified against the positions
        # the earlier strategies' orders leave, so two long-only strategies
        # selling one holding never both get a close leg.
        running = dict(portfolio.positions)
        orders: list[Order] = []
        for index, strategy in enumerate(self._strategies):
            picks = picks_by_strategy[index]
            picks.sort(key=lambda p: p[0], reverse=True)
            decided = strategy.decide(picks, portfolio, prices, as_of)
            failure = failures[index]
            if failure is not None:  # what it could not score it does not sell
                key = str(index)
                keep = unscored_holdings(portfolio, {key: failure}, {}, [key], decided=decided)
                decided = hold_decided(decided, portfolio, prices, keep)
            if self._config.allow_short and not getattr(strategy, "supports_short", False):
                decided = [
                    o
                    for o in classify_all(decided, running)
                    if not (o.side == "sell" and o.position_effect == "open")
                ]
            for order in decided:
                signed = order.quantity if order.side == "buy" else -order.quantity
                running[order.ticker] = running.get(order.ticker, 0.0) + signed
            orders.extend(
                replace(order, client_id=f"{index}:{order.client_id}") for order in decided
            )
        return orders

    # ---- construction pipeline (BL-12) --------------------------------------

    def _account_view(self, fx: BookFx) -> BookFx:
        """``fx`` with a rate of 1 for every ticker of the account's own
        currency."""
        own = {t: 1.0 for t in self._config.universe if t not in self.money.foreign}
        return replace(fx, rates={**own, **fx.rates})

    def _decide_with_pipeline(
        self,
        as_of: datetime,
        prices: dict[str, float],
        native: Mapping[str, float],
        tradable: Sequence[str],
        fx: BookFx | None,
    ) -> list[Order]:
        """The production pipeline over this bar's signals; see the module doc."""
        from stonks.factors.style import safe_style_exposures, uses_style_model
        from stonks.portfolio import returns as portfolio_returns
        from stonks.portfolio.pipeline import (
            PORTFOLIO_STRATEGY,
            BookInput,
            MarketView,
            build_orders,
            vols_from_history,
        )
        from stonks.production.risk import entry_dates_from_fills
        from stonks.production.rules import RiskContext
        from stonks.production.rules.style_exposure import wants_exposures

        construction = self._config.construction_settings
        assert construction is not None
        scoring = begin("scoring")
        keys = [str(i) for i in range(len(self._strategies))]
        signals: dict[str, dict[str, float]] = {}
        unscored: dict[str, ScoreFailure] = {}
        for index, (key, strategy, scorer) in enumerate(
            zip(keys, self._strategies, self._scorers, strict=True)
        ):
            scores: dict[str, float] = {}
            scorer.start_pass()
            shorts = self._config.allow_short and getattr(strategy, "supports_short", False)
            for ticker in tradable:
                r = self._estimate(index, ticker, as_of)
                if r is not None and (
                    r > self._config.threshold or (shorts and r < -self._config.threshold)
                ):
                    scores[ticker] = r
            scorer.raise_if_never_scored()
            failure = scorer.pass_failure(tradable)
            if failure is not None:
                unscored[key] = failure
            signals[key] = scores
        scoring.end()
        self._count_signals(sum(len(scores) for scores in signals.values()))
        portfolio = self._broker.fetch_portfolio()
        history = self._history_until(as_of) if self._needs_history() else {}
        market = MarketView(
            as_of=as_of,
            prices=prices if fx is None else native,
            asset_classes=self._asset_classes,
            vols_annual={} if construction.is_single_winner else vols_from_history(history),
        )
        if fx is not None:
            # the pipeline converts, as it does for a live book
            market = replace(
                market, currencies=self.money.foreign, fx=self.money.rates, fx_day=fx.day
            )
        lookback = portfolio_returns.returns_lookback(construction)
        if lookback is not None:
            # 9.5.1: daily returns through this decision's point-in-time view
            names = {t for scores in signals.values() for t in scores} | set(portfolio.positions)
            past = portfolio_returns.market_history(self._view, names, lookback=lookback)
            market = replace(market, returns_history=past.returns, volumes=past.volumes)
            if uses_style_model(construction):
                # 22.4: style exposures through the point-in-time view
                exposures = safe_style_exposures(self._view, sorted(names), as_of)
                market = replace(market, factor_exposures=exposures)
        weights = self._config.strategy_weights
        policy = self._config.risk
        context = None
        if policy is not None:
            context = RiskContext(
                portfolio=portfolio,
                prices=market.prices,
                asset_classes=self._asset_classes,
                policy=policy,
                history=history,
                equity_curve=[(ts.date(), value) for ts, value in self._equity],
                entry_dates=entry_dates_from_fills(
                    (f.ticker, f.side, f.quantity, as_datetime(f.filled_at).date())
                    for f in getattr(self._broker, "fills", ())
                ),
                allow_short=self._config.allow_short,
                margin=getattr(self._broker, "margin", None),
                borrow=getattr(self._broker, "borrow", None),
                factor_exposures=(
                    safe_style_exposures(
                        self._view, sorted({*history, *portfolio.positions}), as_of
                    )
                    if wants_exposures(policy)
                    else None
                ),
            )
        book = BookInput(
            portfolio=portfolio,
            construction=construction,
            risk=policy,
            strategy_weights=None if weights is None else dict(zip(keys, weights, strict=True)),
            prior_attribution=self._attribution,
            risk_context=context,
            allow_short=self._config.allow_short,
            lots=self._lot_rule,
            unscored=unscored,
            currency=None if fx is None else fx.currency,
        )

        def client_id(strategy_id: str | None, ticker: str, side: SideToken) -> str:
            return f"{strategy_id or PORTFOLIO_STRATEGY}:{as_of.isoformat()}:{ticker}:{side}"

        result = build_orders(
            signals,
            book,
            market,
            strategies=lambda key: self._strategies[int(key)],
            exit_owner=lambda: self._exit_owner(portfolio.positions),
            client_id=client_id,
        )
        self.target_books[as_of] = result.target_book
        self._pipeline_lots = result.lots
        self._attribution = {**self._attribution, **result.attribution}
        stamp = as_of.isoformat()
        return [
            o if stamp in o.client_id else replace(o, client_id=f"{o.client_id}@{stamp}")
            for o in result.orders
        ]

    # ---- block scoring (REQ-LEAD-SPEED-5) -----------------------------------

    @timed("scoring")
    def _load_blocks(self, stamps: list[datetime]) -> list[BlockLookup | None]:
        """Each strategy's block of scores for every bar of the run, read
        through the point-in-time view at the last bar, or ``None`` where
        it scores one by one (``strategies/block.py``)."""
        if not stamps or not self._config.block_scoring:
            return [None] * len(self._strategies)
        from stonks.strategies._common import decision_interval
        from stonks.strategies.block import load_block

        view = self._pit.at(stamps[-1], decision_interval=self._config.interval)
        with decision_interval(self._config.interval):
            return [
                load_block(strategy, self._config.universe, stamps, view)
                for strategy in self._strategies
            ]

    def _estimate(self, index: int, ticker: str, as_of: datetime) -> float | None:
        """Strategy ``index``'s score of ``ticker`` at ``as_of``: from its
        block when it has one for this bar, else one call."""
        block = self._blocks[index] if index < len(self._blocks) else None
        if block is not None and block.has(as_of):
            return block.score(ticker, as_of)
        return self._scorers[index].estimate(ticker, as_of, self._view)

    def _count_signals(self, n: int) -> None:
        if n:
            self.activity.signal_days += 1
            self.activity.signals += n

    def _exit_owner(self, positions: Mapping[str, float]) -> str | None:
        """The strategy behind the most recent fill on a held ticker."""
        owners = [self._fill_owner[t] for t, q in positions.items() if q and t in self._fill_owner]
        return max(owners)[1] if owners else None

    @timed("reading")
    def _load_history(self, bars_by_ts: Mapping[datetime, object]) -> dict[str, pd.DataFrame]:
        """Daily adjusted history for the pipeline's volatilities and risk
        context: ``history_bars`` before the window plus the window itself.
        Only loaded when a decision reads it (``_needs_history``)."""
        if not self._needs_history() or not bars_by_ts:
            return {}
        from stonks.production.prices import load_history

        end = max(bars_by_ts).date()
        days = len({ts.date() for ts in bars_by_ts})
        history = load_history(
            self._lake,
            list(self._config.universe),
            end,
            bars=self._config.history_bars + days,
        )
        self._raw_closes = self._load_raw_closes(end)
        return history

    def _needs_history(self) -> bool:
        """Whether a pipeline decision reads the daily history: for the
        volatilities of every constructor but ``single_winner``, and for the
        risk context (its rules and style exposures) when a policy is set."""
        construction = self._config.construction_settings
        if construction is None:
            return False
        return not construction.is_single_winner or self._config.risk is not None

    def _load_raw_closes(self, end: date) -> dict[str, dict[date, float]]:
        """Unadjusted daily closes up to ``end``, per ticker, for rebasing
        the pipeline history (see the module doc)."""
        universe = list(self._config.universe)
        frame = self._lake.sql(
            f"SELECT ticker, timestamp, close FROM {bars_relation(self._lake, universe, '1d')}"
            " WHERE ticker = ANY(?) AND interval = '1d' AND timestamp < ?",
            [universe, day_start(end + timedelta(days=1))],
        )
        out: dict[str, dict[date, float]] = {}
        row: Any
        for row in frame.itertuples(index=False):
            if row.close is not None and not pd.isna(row.close) and row.close > 0:
                out.setdefault(str(row.ticker), {})[_as_date(row.timestamp)] = float(
                    row.close
                ) * self.money.units.scale(row.ticker)
        return out

    def _history_until(self, as_of: datetime) -> dict[str, pd.DataFrame]:
        """History a decision at ``as_of`` may see: daily bars dated on or
        before its day for a daily run (the bar closed at the decision),
        strictly before it for intraday runs (today's daily bar is not
        complete yet)."""
        last = as_of.date()
        if self._config.interval != Interval.DAY_1:
            last -= timedelta(days=1)
        cutoff = pd.Timestamp(last)
        out: dict[str, pd.DataFrame] = {}
        for ticker, frame in self._history.items():
            visible = frame.loc[:cutoff].tail(self._config.history_bars)
            if not visible.empty:
                out[ticker] = self._rebased(ticker, visible)
        return out

    def _rebased(self, ticker: str, frame: pd.DataFrame) -> pd.DataFrame:
        """``frame`` scaled so its last close is that day's raw close: any
        split or dividend after the slice drops out (RS-15)."""
        raw = self._raw_closes.get(ticker, {}).get(_as_date(frame.index[-1]))
        last = frame["close"].iloc[-1] if "close" in frame else None
        if raw is None or last is None or pd.isna(last) or last <= 0:
            return frame
        factor = raw / float(last)
        if abs(factor - 1.0) <= 1e-12:
            return frame
        out = frame.copy()
        for col in ("open", "high", "low", "close", "adj_close"):
            if col in out:
                out[col] = out[col] * factor
        # volume moves the other way (``load_history`` adjusted it with the
        # prices), so close x volume stays the dollar volume that traded and
        # a split after the slice drops out of the liquidity rule too
        if "volume" in out:
            out["volume"] = volume_against_price(cast(pd.Series, out["volume"]), factor)
        return out


_BAR_COLUMNS = """b.timestamp, b.ticker, b.open, b.high, b.low, b.close, b.adj_close,
                   b.volume, COALESCE(i.asset_class, 'equity') AS asset_class,
                   i.delisted_date, i.delisting_reason, i.delisting_price"""


def _float(value, unit: float = 1.0) -> float | None:
    return None if pd.isna(value) else float(value) * unit


def _to_window_bounds(start, end) -> tuple[datetime, datetime]:
    return day_start(start), day_end(end)


def _as_date(value) -> date:
    """A membership date from DuckDB / pandas as a plain ``date``."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return cast(date, pd.Timestamp(value).date())
