"""Production tick — one-shot entrypoint invoked by an external scheduler.

Each invocation is a fresh process. State lives in SqliteState + DuckDBLake;
the tick is stateless across runs. A tick has three phases (BL-12, design
``docs/design/accounts-and-modes.md`` section 5):

1. **Signal phase.** Every active strategy is scored once over the universe
   (:class:`~stonks.production.ranker.Ranker`); shadow strategies are scored
   once too when a book or the model books need them. The instance that
   scored is the instance that decides (:class:`StrategyPool`), so per-day
   state from ``estimate_return`` reaches ``decide``.
2. **Portfolio phase.** For each book of the :class:`TickPlan` (by default
   one: the default portfolio ``pf_default`` over every active strategy,
   today's single book), the construction pipeline
   (:func:`stonks.portfolio.pipeline.build_orders`) turns that book's
   signals into orders: its constructor (``single_winner`` by default), its
   risk policy, then its broker. Orders, fills and snapshots carry the
   book's ``portfolio_id``; position attribution and other
   ``"portfolio"``-stage hooks run in the transaction that writes them.
   With several books, each one soft-fails alone.
3. **Model books and hooks.** The shadow strategies' model books advance
   (``production.shadow``), strictly after the real ledgers committed, then
   the ``"tick"``-stage hooks run (``production.hooks``).

Orders are idempotent via a deterministic ``client_id`` derived from
(as_of date, portfolio, strategy_id, ticker, side), not from the per-run
``tick_id``, which stays unique so every run gets its own ``tick_runs`` row.
The default portfolio keeps the pre-accounts format
``<as_of>:<strategy>:<ticker>:<side>`` so a same-day re-run across the
upgrade still recognises its orders; every other portfolio's ids read
``<as_of>:<portfolio_id>:<strategy>:<ticker>:<side>``. Re-running a crashed
tick for the same ``as_of`` therefore reproduces the same client_ids, and
any order already in ``orders`` (unless ``rejected`` / ``cancelled``) is
skipped instead of being submitted (and applied to the portfolio) again.

The broker is the simulated one unless ``TickSettings.broker_kind`` opts in
to an external broker (``alpaca``, built by ``broker_factory``) for the
default portfolio. Then the tick reconciles open orders before deciding,
takes the portfolio from the broker account, commits each order row as
``pending`` *before* submitting it (so a crash never leaves a submitted
order unrecorded) and books statuses and fills only through
``execution.reconcile``, from the broker's state looked up by client id.
Other broker portfolios wait for their connection's trading adapter (S3/S6)
and are skipped.

Corporate actions: before anything decides, splits and cash dividends whose
ex-date falls after the stored snapshot's ``as_of`` and on or before this
tick's ``as_of`` are applied to the stored portfolio (simulated broker; an
external broker's account already reflects them) and splits to orders
still working from earlier ticks, exactly once per event; see
``production.corporate_actions``. Valuing and sizing stay on raw quotes.

A database still on the pre-accounts schema (no ``portfolio_id`` columns)
runs the default book only and writes the pre-accounts columns.
"""

from __future__ import annotations

import json
import os
import socket
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from time import perf_counter, sleep
from typing import Any, Literal, cast, get_args
from urllib.parse import quote

from stonks.accounts.book import BookSpec
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID, Mode, Subscription
from stonks.accounts.models import Portfolio as AccountPortfolio
from stonks.accounts.paper import ensure_paper_account, paper_account_id
from stonks.accounts.retirement import ChoiceState, stopped_follows
from stonks.backtest.costs import CostModel, CostModelSettings, FixedCostModel
from stonks.backtest.fills import ExecutionSettings
from stonks.backtest.simulated_broker import FinancingEvent, SimulatedBroker
from stonks.backtest.tax_facts import with_tax_facts
from stonks.config_overrides.fingerprint import settings_fingerprint
from stonks.config_overrides.store import OverrideStore
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.give_way import comes_first
from stonks.core.interval import Interval
from stonks.core.progress import counted
from stonks.core.protocols import Broker, Strategy
from stonks.core.types import Fill, Order, OrderStatus, Portfolio
from stonks.execution.borrow import BorrowSource
from stonks.execution.brokers.base import (
    BrokerKind,
    BrokerMode,
    LiveAccountState,
    MarginPreviewer,
    OrderRejectedError,
    OrderStateSource,
    close_broker,
)
from stonks.execution.brokers.simulated import SimulatedCosts
from stonks.execution.fee_fx import lake_rates, stamp_fee_rates
from stonks.execution.order_state import write_state
from stonks.execution.orders import SideToken, make_client_id
from stonks.execution.reconcile import (
    NON_TERMINAL_STATUSES,
    fill_live_values,
    order_live_values,
    startup_reconcile,
    utc_iso,
)
from stonks.execution.send import send_one
from stonks.factors.style import safe_style_exposures, uses_style_model
from stonks.fx import FxRates, load_fx_rates
from stonks.fx.units import price_scales
from stonks.ingest.data_dependencies import (
    DataAgeSettings,
    DataKind,
    index_universe_ids,
    kinds_for_strategy,
    last_updates,
    stale_kinds,
)
from stonks.lab.dataset import listed_tickers
from stonks.lifecycle.calibration import track_calibration
from stonks.logging import get_logger, log_context
from stonks.notify import Notification, Notifier
from stonks.notify.events import Urgency, batch_key, name_some
from stonks.plans.guard import plan_portfolios
from stonks.portfolio import returns as portfolio_returns
from stonks.portfolio.explain import TickerDecision
from stonks.portfolio.explain import explain as explain_decisions
from stonks.portfolio.explain import mark as mark_decisions
from stonks.portfolio.lots import LotRule, LotSettings, book_lot_rule, broker_lot_profile
from stonks.portfolio.pipeline import (
    PORTFOLIO_STRATEGY,
    BookInput,
    ConstructionSettings,
    FillCosts,
    MarketView,
    apply_book_risk,
    build_orders,
    vols_from_history,
)
from stonks.portfolio.unscored import still_held
from stonks.processes import owner_alive, this_owner
from stonks.production.auto_pause import (
    broker_error_reason,
    is_short_outage,
    pause_auto,
    strategy_not_active_reason,
)
from stonks.production.corporate_actions import (
    CorporateActionPlan,
    PlanRun,
    adjust_orders_for_splits,
    adjust_working_orders,
    apply_corporate_actions,
    event_as_dict,
    ledger_enabled,
    load_corporate_actions,
    plan_corporate_actions,
    record_as_dict,
    record_plan,
    working_orders,
)
from stonks.production.decay import DecaySettings
from stonks.production.decisions import prune_decisions
from stonks.production.decisions import record_decisions as _store_decisions
from stonks.production.decisions_settings import DecisionSettings
from stonks.production.demotions import GATE as STRATEGY_DEMOTED_GATE
from stonks.production.demotions import demoted_strategies
from stonks.production.entries import (
    as_entry_fill,
    book_entries,
    ledger_entry_fills,
    unknown_entries,
)
from stonks.production.feature_drift_settings import FeatureDriftSettings
from stonks.production.financing import (
    broker_borrow_source,
    last_accrual,
    live_short_financing,
    record_accrual,
    short_account,
)
from stonks.production.halts import active_halts, halted_by_data, halts_enabled
from stonks.production.hooks import (
    GateContext,
    NotifySignal,
    PortfolioHookContext,
    TickHookContext,
    run_gates,
    run_portfolio_hooks,
    run_tick_hooks,
)
from stonks.production.hooks.attribution import holding_shares
from stonks.production.ledger import ledger_columns, ledger_filter
from stonks.production.live.context import LiveContext
from stonks.production.live.paper_controls import paper_controls
from stonks.production.live.runaway import runaway_reason
from stonks.production.live.settings import LiveSettings
from stonks.production.live.stages import get_stage, trades_real_money
from stonks.production.live.stops import (
    ACCOUNT_UNREAD,
    StopBars,
    book_settings,
    enabled_settings,
    load_working_stops,
    plan_book,
    read_stop_bars,
    record_paper_plan,
    send_stop_plan,
    stops_recorded,
    sweep_paper_stops,
    tag_exits,
    write_as_filled,
)
from stonks.production.monitor_settings import RiskMonitorSettings
from stonks.production.not_trading import (
    NotTrading,
    fetched_every_evening,
    find_not_trading,
)
from stonks.production.order_lineage import data_lineage, stamp_lineage
from stonks.production.own_lists import OwnList, names_of, own_lists
from stonks.production.ownership import (
    drop_unowned_crossings,
    managed_view,
    manual_positions,
    merge_holdings,
    owned_positions,
    strip_holdings,
    without_sleeve,
)
from stonks.production.paper_fills import (
    PaperFillMode,
    PaperSweep,
    record_open_fills,
    sweep_paper_orders,
)
from stonks.production.portfolio_runs import PortfolioRun, last_decided, record_run, runs_recorded
from stonks.production.price_loss import (
    PriceEvidence,
    VendorWatch,
    stale_positions,
    sync_vendor_halt,
    watch_book,
)
from stonks.production.prices import PriceBook, held_tickers, load_history, load_prices
from stonks.production.prices_job import prices_job_note
from stonks.production.quit_rule import QuitRuleSettings
from stonks.production.ranker import Ranker, SignalSet, StrategyPool
from stonks.production.risk import RiskPolicy, build_risk_context, needs_risk_context
from stonks.production.risk_limit_sets import limits_entry
from stonks.production.rules import RiskAdjustment, RiskContext
from stonks.production.shadow import (
    evaluate_books,
    evaluate_shadow_strategies,
    shadow_book,
    shadow_held_tickers,
)
from stonks.production.signals import record_signals, signals_recorded
from stonks.production.strategy_stops import GATE as STRATEGY_STOP_GATE
from stonks.production.strategy_stops import gate_stopped, stopped_strategies
from stonks.production.tca import (
    annotate_orders,
    decision_values,
    record_arrival_quote,
    strategy_decision_notes,
    tca_recorded,
)
from stonks.production.tick_deadline import TickDeadline, TickTimeoutError
from stonks.production.tick_lock import tick_lock
from stonks.production.tickets import (
    hard_to_borrow_orders,
    order_windows,
    sync_submitted,
    ticket_hold,
    tickets_recorded,
    write_tickets,
)
from stonks.production.universe import resolve_tick_universe
from stonks.production.version_books import (
    VersionBook,
    active_version_books,
    version_held_tickers,
)
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.store.restore_marks import restore_of
from stonks.store.state import SqliteState
from stonks.strategies._common import decision_interval
from stonks.strategies.soft_fail import ScoreFailure

TickStatus = Literal["ok", "partial", "error", "noop"]
_DBTickStatus = Literal["running", "ok", "partial", "error"]

_log = get_logger("stonks.production.tick")

#: Builds the tick's broker around the portfolio it trades (a simulated
#: broker trades that object in memory; an external one ignores it).
BrokerFactory = Callable[[Portfolio], Broker]

#: Opens the trading adapter of a broker portfolio's connection (auto mode).
TraderFactory = Callable[[AccountPortfolio], Broker]

#: What a book trades: ``legacy`` (the single default book), ``paper`` (a
#: simulated account) or ``auto`` (a broker account).
BookMode = Literal["legacy", "paper", "auto"]

#: Halt kinds that count as breaking a book's risk limits (the auto gate's
#: paper days restart after one).
_BREACH_KINDS = frozenset({"month_loss", "week_loss", "drawdown"})

#: Quantities closer than this are equal (a fill of the whole order).
_QTY_EPSILON = 1e-9
#: The default execution: every order in full at its price (no fill model).
_IMMEDIATE_FILLS = ExecutionSettings.model_validate({})

#: Bars of daily history the volatility-aware constructors read.
_VOL_HISTORY_BARS = 260


class BackdatedTickError(ValueError):
    """A non-dry-run tick was asked to trade a date earlier than the latest
    portfolio snapshot. Trading it would apply today's portfolio to an old
    date and write a new "latest" snapshot that belongs in the past.
    Entrypoints treat every refused tick date as this error."""


class FutureTickError(BackdatedTickError):
    """A non-dry-run tick was asked to trade a date after today (UTC). Its
    snapshot would block every real tick until that date, and its run
    would count as a paper day that never happened (BE-27)."""


@dataclass(frozen=True)
class TickSettings:
    universe: Sequence[str]
    threshold: float = 0.0
    initial_cash: float = 10_000.0
    #: Legacy flat costs of the simulated broker and the risk layer's cash
    #: estimate. Only used when ``costs`` is None.
    slippage_bps: float = 0.0
    fee_per_trade: float = 0.0
    #: The simulated broker's cost model (``[backtest.costs]``, the one
    #: backtests use); the risk layer's cash estimate uses it too. Exclusive with ``slippage_bps`` / ``fee_per_trade``:
    #: ``build_tick_settings`` resolves the precedence.
    costs: CostModelSettings | None = None
    # Closes older than this many calendar days before ``as_of`` are ignored,
    # so delisted / failed-ingest tickers never fill at months-old prices.
    max_price_staleness_days: int = 7
    #: REQ-PORT-TICK-10: the longest the scoring phase and one book may take
    #: (``production.tick_deadline``).
    signal_timeout_seconds: float = 3600.0
    book_timeout_seconds: float = 900.0
    risk: RiskPolicy = field(default_factory=RiskPolicy)
    # Evaluate shadow strategies against virtual portfolios (never traded).
    shadow_enabled: bool = True
    # "simulated" (default) trades in memory against the snapshot portfolio.
    # "alpaca" trades through ``run_tick``'s ``broker_factory``; the broker
    # account is then the source of truth for the portfolio.
    broker_kind: BrokerKind = "simulated"
    #: Whose money the default book trades (``simulated``, ``paper`` or
    #: ``live``), recorded on every tick summary. ``None`` resolves from
    #: ``broker_kind``: ``simulated``, else ``live``, so an unknown external
    #: account never reads as paper money.
    broker_mode: BrokerMode | None = None
    #: Fraction of each cash dividend withheld as tax (0 = credit in full).
    dividend_withholding_rate: float = 0.0
    #: ``[production.construction]``: the global constructor and no-trade
    #: buffer; a portfolio's ``construction_json`` is merged on top.
    construction: ConstructionSettings = field(default_factory=ConstructionSettings)
    #: Which strategies keep a model book: ``"shadow"`` (today) or ``"all"``
    #: non-retired strategies (design section 5; go-live then reads them).
    model_books: Literal["shadow", "all"] = "shadow"
    #: ``[production.quit_rule]``: read by the ``quit_rule`` tick hook.
    quit_rule: QuitRuleSettings = field(default_factory=QuitRuleSettings)
    #: ``[production.risk_monitor]`` and ``[production.decay]``: read by the
    #: ``risk_monitor`` tick hook.
    risk_monitor: RiskMonitorSettings = field(default_factory=RiskMonitorSettings)
    decay: DecaySettings = field(default_factory=DecaySettings)
    #: ``[production.feature_drift]``: read by the ``feature_drift`` tick hook.
    feature_drift: FeatureDriftSettings = field(default_factory=FeatureDriftSettings)
    #: ``[lifecycle] stale_candidate_days``: read by the ``stale_candidates``
    #: tick hook (REQ-STRAT-MODEL-18).
    stale_candidate_days: int = 60
    #: REQ-DATA-LOSS-7: past these ages index membership, fundamentals or
    #: calendars hold the strategies that read them from opening anything.
    data_age: DataAgeSettings = field(default_factory=DataAgeSettings)

    #: ``[production.decisions]``: why a ticker did or did not trade (23.7).
    decisions: DecisionSettings = field(default_factory=DecisionSettings)
    #: A scoped tick (explicit tickers, e.g. a crypto-only job) trades only
    #: tickers of ``universe``: holdings outside it are marked but never
    #: traded, not even sold (TO-04). The full tick over the configured
    #: universe is unscoped, so a holding that left the universe is sold.
    scoped: bool = False
    #: Per ticker, the daily bar a scheduled tick must see before it buys
    #: (the session that closed by the fire time, TO-10). A ticker whose
    #: latest bar is older (the price ingest failed) is marked and sellable
    #: but not buyable. None (manual ticks): the staleness window only.
    bars_due: Mapping[str, date] | None = None
    #: The configured universe (a list or a stored universe's id), whose bars
    #: are fetched every evening: what tells a suspended name from a late
    #: price (``stonks.production.not_trading``).
    fetched_daily: str | Sequence[str] = ()
    #: Worker processes of the signal phase (``production.scoring``); 1
    #: scores in this process.
    scoring_workers: int = 1
    #: Fewest estimates (opted-in strategies x tickers) worth a pool.
    parallel_min_estimates: int = 2000
    #: The stored universe the full tick trades (``[production].universe``
    #: as an id): the ranker skips names that are not members on the tick
    #: date (BL-49). ``None`` for a ticker list or a scoped tick.
    universe_id: str | None = None
    #: ``[production.live]``: live books may decide now and submit in the
    #: window before the next open (order tickets, roadmap 19.8).
    live: LiveSettings = field(default_factory=LiveSettings)
    #: How a simulated (paper) book fills (P21): ``next_open`` keeps each
    #: order working and fills it at the next session's open, as a
    #: backtest does (``production.paper_fills``); ``close`` fills at once
    #: at the latest close (the old convention). ``build_tick_settings``
    #: passes ``[production] paper_fills`` (``next_open`` by default); a
    #: direct construction keeps ``close``.
    paper_fills: PaperFillMode = "close"
    #: ``[production] paper_controls`` (REQ-PORT-PRE-9): a paper book runs
    #: the notional caps, the share cap and the price band as a live book
    #: does. ``build_tick_settings`` passes it (on by default); a direct
    #: construction leaves it off.
    paper_controls: bool = False
    #: ``[backtest.execution]``: the fill model paper books fill through
    #: at the next open, the one backtests use.
    execution: ExecutionSettings = _IMMEDIATE_FILLS
    #: ``[backtest.lots]``: paper and model books round order sizes to lots
    #: as backtests do (P21, roadmap 23.1). Live books use their broker's.
    lots: LotSettings = field(default_factory=LotSettings)
    #: Per portfolio, the tickers an intraday engine book owns there (its
    #: sleeve, owner decision ADV10). The daily trading run leaves them
    #: alone in that portfolio: it never decides on, buys or sells them.
    engine_sleeves: Mapping[str, frozenset[str]] = field(default_factory=dict)
    #: ``[production] tick_budget_minutes`` in seconds: a tick that runs
    #: longer sends one admin alert (REQ-PORT-TICK-21). It never stops it.
    budget_seconds: float = 600.0
    #: ``[lab] benchmark``: a lab run lists it to a strategy that ranks, so
    #: the tick does too (REQ-PORT-TICK-25).
    benchmark: str = "auto"
    #: ``scoped`` ticks: the configured universe, a list or a stored
    #: universe's id. A strategy that ranks ranks the tick's few tickers
    #: among all of it, so the best of a few weak names is not a pick.
    ranked_universe: str | Sequence[str] = ()
    #: The fingerprint of the full effective settings this tick was built
    #: from (REQ-ACCT-SET-7). ``None`` (a direct construction): the tick
    #: fingerprints these tick settings instead.
    settings_hash: str | None = None
    #: The strategies that choose from a stored universe of their own, each
    #: with its list on the day (REQ-FLOW-BLOCK-20). ``None``: the tick
    #: resolves them itself.
    own_lists: Mapping[str, OwnList] | None = None

    def names(self, strategy_ids: Collection[str] | None = None) -> list[str]:
        """The tick's universe and what the lists of ``strategy_ids``
        (default: every strategy) add to it."""
        return list(dict.fromkeys([*self.universe, *names_of(self.own_lists or {}, strategy_ids)]))

    def __post_init__(self) -> None:
        self.simulated_costs  # noqa: B018 - validates costs vs legacy (not both)
        simulated = self.broker_kind == "simulated"
        if self.broker_mode is None:
            object.__setattr__(self, "broker_mode", "simulated" if simulated else "live")
        elif (self.broker_mode == "simulated") != simulated:
            raise ValueError(
                f"broker_mode={self.broker_mode!r} contradicts broker_kind={self.broker_kind!r}"
            )
        if not 0.0 <= self.dividend_withholding_rate <= 1.0:
            raise ValueError(
                f"dividend_withholding_rate must be in [0, 1], got {self.dividend_withholding_rate}"
            )

    @property
    def simulated_costs(self) -> SimulatedCosts:
        return SimulatedCosts(
            model=self.costs, slippage_bps=self.slippage_bps, fee_per_trade=self.fee_per_trade
        )

    @property
    def cost_model(self) -> CostModel:
        """The model the simulated broker fills through; TCA records its
        estimate on every order as the modelled cost (BL-32)."""
        if self.costs is not None:
            return self.costs.build()
        return FixedCostModel(self.slippage_bps, self.fee_per_trade)

    def with_market_taxes(self, lake: Any, tickers: Iterable[str], as_of: date) -> TickSettings:
        """These settings with what decides the market tax of ``tickers``
        on ``as_of``, so paper fills, cash checks and TCA charge what a
        backtest charges."""
        if self.costs is None:
            return self
        costs = with_tax_facts(self.costs, lake, tickers, end=as_of)
        return self if costs is self.costs else replace(self, costs=costs)

    def lot_rule(self, *, external: bool) -> LotRule:
        """The lot rule of a book: its broker's profile at a real broker
        (IBKR: whole shares), else ``[backtest.lots]`` as in a backtest."""
        profile = broker_lot_profile(self.broker_kind) if external else None
        return self.lots.rule(profile)

    @property
    def fill_costs(self) -> FillCosts:
        return FillCosts(
            slippage_bps=self.slippage_bps, fee_per_trade=self.fee_per_trade, model=self.costs
        )


def _book_lots(settings: TickSettings, broker: object) -> LotRule:
    """The lot rule of a book. A book at a real broker also takes the
    broker's answer per instrument, asked for the tickers it orders only,
    whole shares where the broker gives none (REQ-LEAD-BUY-7)."""
    rule = settings.lot_rule(external=broker is not None)
    if broker is None:
        return rule
    return book_lot_rule(rule, broker)


@dataclass(frozen=True)
class TickBook:
    """One book the tick trades.

    ``legacy``: the single book of an install whose subscriptions aren't
    wired into the tick yet: every active strategy, equal weight, the global
    risk policy and constructor (``spec.strategy_weights`` is ``None``).
    Otherwise the book's strategies are its subscriptions."""

    spec: BookSpec
    owner_id: str | None = None
    #: Subscription id per strategy (for attribution).
    subscription_ids: Mapping[str, str] = field(default_factory=dict)
    legacy: bool = False
    #: ``paper`` or ``auto`` for a subscription book (``None``: legacy).
    mode: Literal["paper", "auto"] | None = None
    #: The broker portfolio an auto book trades through its connection.
    account: AccountPortfolio | None = None
    #: For a broker portfolio's paper account: that broker portfolio.
    parent_id: str | None = None
    #: Strategies that left ``active`` with their owner asked about what they
    #: hold here (REQ-STRAT-XA-2), and the answer. They place nothing but the
    #: exits of an "exit".
    stopped: Mapping[str, ChoiceState] = field(default_factory=dict)

    @property
    def portfolio_id(self) -> str:
        return self.spec.portfolio_id

    @property
    def run_mode(self) -> BookMode:
        if self.legacy or self.mode is None:
            return "legacy"
        return self.mode

    def subscriptions_in(self, mode: Mode) -> list[str]:
        """Ids of this book's subscriptions in ``mode``."""
        return sorted(
            sid
            for strategy, sid in self.subscription_ids.items()
            if self.spec.strategy_modes.get(strategy) is mode
        )


@dataclass(frozen=True)
class TickPlan:
    """The books one tick trades and the notify-mode subscriptions it
    records signals for."""

    books: tuple[TickBook, ...]
    notify: tuple[Subscription, ...] = ()
    #: Opens a connection's trading adapter for auto books (``None``: auto
    #: books other than the legacy live default are skipped).
    traders: TraderFactory | None = field(default=None, compare=False)
    #: Problems the plan found that an operator should hear about (BE-10).
    notices: tuple[str, ...] = ()

    @classmethod
    def default(cls, settings: TickSettings) -> TickPlan:
        """Today's single book: ``pf_default`` over every active strategy."""
        spec = BookSpec(
            portfolio_id=DEFAULT_PORTFOLIO_ID,
            risk=settings.risk,
            broker="connection" if settings.broker_kind != "simulated" else "simulated",
            initial_cash=float(settings.initial_cash),
        )
        return cls(books=(TickBook(spec=spec, legacy=True),))


@dataclass(frozen=True)
class BookResult:
    portfolio_id: str
    status: TickStatus
    winner_strategy_id: str | None
    orders_placed: int
    fills: int
    summary: dict[str, Any] = field(default_factory=dict)
    #: Why the account could not be read after its orders went out, when
    #: that alone made the run partial.
    read_error: Exception | None = None
    #: What stopped the book (``status == "error"``).
    failure: Exception | None = None


@dataclass(frozen=True)
class BookDecision:
    """What a dry run decided for one book, before anything is sent: the
    live preview (roadmap 19.9) reads it through ``run_tick(order_sink=...)``."""

    portfolio_id: str
    #: Sells first, then buys, after every risk rule, safeguard and account rule.
    orders: tuple[Order, ...]
    adjustments: tuple[RiskAdjustment, ...]
    #: The book's broker while it is open (``None``: simulated).
    broker: Broker | None
    #: The live context the safeguards saw (``None``: not a live book).
    live: LiveContext | None
    portfolio: Portfolio


OrderSink = Callable[[BookDecision], None]


@dataclass(frozen=True)
class TickResult:
    tick_id: str
    status: TickStatus
    winner_strategy_id: str | None
    orders_placed: int
    fills: int
    portfolios: tuple[BookResult, ...] = ()
    dry_run: bool = False
    broker_mode: BrokerMode = "simulated"


def run_tick(
    state: SqliteState,
    lake: DuckDBLake,
    registry: StrategyRegistry,
    settings: TickSettings,
    as_of: date | None = None,
    dry_run: bool = False,
    notifier: Notifier | None = None,
    broker_factory: BrokerFactory | None = None,
    plan: TickPlan | None = None,
    order_sink: OrderSink | None = None,
) -> TickResult:
    """``plan``: the books to trade (default :meth:`TickPlan.default`; build
    one from portfolios and subscriptions with :func:`load_tick_plan`).
    ``order_sink``: a dry run hands each book's decided orders to it
    (ignored by a real run). Every log line inside carries the
    ``tick_id``, from the gates, the halts and the risk rules too
    (REQ-PORT-CC-5)."""
    as_of = as_of or utc_today()
    tick_id = _new_tick_id(as_of)
    # REQ-PORT-TICK-9: one real tick at a time per install, whichever
    # process starts it (API, schedulers, CLI). A dry run writes no orders.
    guard = nullcontext() if dry_run else tick_lock(state)
    with guard, comes_first(), log_context(tick_id=tick_id):
        return _run_tick(
            state, lake, registry, settings, as_of, dry_run, notifier, broker_factory, plan,
            order_sink, tick_id=tick_id,
        )  # fmt: skip


def _run_tick(
    state: SqliteState,
    lake: DuckDBLake,
    registry: StrategyRegistry,
    settings: TickSettings,
    as_of: date,
    dry_run: bool,
    notifier: Notifier | None,
    broker_factory: BrokerFactory | None,
    plan: TickPlan | None,
    order_sink: OrderSink | None,
    *,
    tick_id: str,
) -> TickResult:
    started = _iso_now()
    log = _log.bind(tick_id=tick_id, as_of=as_of.isoformat(), dry_run=dry_run)
    plan = plan or TickPlan.default(settings)
    if not dry_run:
        today = utc_today()
        if as_of > today:
            raise FutureTickError(
                f"as_of {as_of.isoformat()} is after today ({today.isoformat()}); "
                "only a dry run may look ahead"
            )
        _refuse_backdated(state, as_of, log, [b.portfolio_id for b in plan.books])

    _insert_tick_row(state, tick_id, started, settings)
    _RUNNING.add(tick_id)
    opened: list[object] = []

    # Any failure past this point closes the tick as 'error' so the ledger
    # never keeps a row stuck at 'running'; the exception still propagates.
    try:
        # RS-03: the tick decides on daily bars, so a strategy sees a bar of
        # any interval only once it has closed by the day's close (a 24/7
        # market's midnight decision would otherwise read like an intraday one).
        with decision_interval(Interval.DAY_1):
            result = _run_tick_body(
                state,
                lake,
                registry,
                settings,
                as_of,
                dry_run,
                tick_id=tick_id,
                log=log,
                notifier=notifier,
                broker_factory=_noted(broker_factory, opened),
                plan=replace(plan, traders=_noted(plan.traders, opened)),
                order_sink=order_sink if dry_run else None,
            )
    except (Exception, KeyboardInterrupt) as exc:  # Ctrl+C in the shell closes it too
        log.error("tick.error", error=str(exc), error_type=type(exc).__name__)
        try:
            _close_tick(
                state,
                tick_id,
                status="error",
                summary={
                    "error": str(exc),
                    "error_type": type(exc).__name__,
                    **_run_facts(settings, dry_run, lake),
                },
            )
        except Exception as close_exc:  # pragma: no cover - best effort
            log.error("tick.close_failed", error=str(close_exc))
        _safe_notify(notifier, _failed_notification(exc, tick_id, as_of), log)
        raise
    finally:
        _RUNNING.discard(tick_id)
        # IBKR lets one session hold an API client id. Kept open here, the
        # submit, stop and cancel jobs of another process could not connect.
        for broker in reversed(opened):
            close_broker(broker)
    failure = _default_book_failure(plan, result)
    if failure is not None:
        _safe_notify(notifier, _failed_notification(failure, tick_id, as_of), log)
        raise failure
    if result.status == "partial":
        _safe_notify(notifier, _partial_notification(result, as_of), log)
    if not dry_run:
        for notice in plan.notices:
            log.warning("tick.plan_notice", notice=notice)
            _safe_notify(
                notifier,
                Notification(
                    level="warning",
                    title="default book unmanaged",
                    message=notice,
                    fields={"tick_id": tick_id, "as_of": as_of.isoformat()},
                ),
                log,
            )
    return result


def _noted[**P, B](
    open_broker: Callable[P, B] | None, opened: list[object]
) -> Callable[P, B] | None:
    """``open_broker`` that keeps what it opens in ``opened``, to be closed."""
    if open_broker is None:
        return None

    def opener(*args: P.args, **kwargs: P.kwargs) -> B:
        broker = open_broker(*args, **kwargs)
        opened.append(broker)
        return broker

    return opener


def _insert_tick_row(
    state: SqliteState, tick_id: str, started: str, settings: TickSettings
) -> None:
    """The ``running`` row, with the settings the tick runs with: their
    fingerprint and the console overrides in force (REQ-ACCT-SET-7)."""
    owner = json.dumps({OWNER_KEY: tick_owner()})
    if "settings_hash" not in _table_columns(state, "tick_runs"):  # before migration 109
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status, summary_json)"
            " VALUES (?, ?, 'running', ?)",
            [tick_id, started, owner],
        )
        return
    try:
        digest: str | None = settings.settings_hash or settings_fingerprint(settings)
        overrides: str | None = json.dumps(OverrideStore(state).values(), sort_keys=True)
    except Exception as exc:  # the record never stops a tick
        _log.warning("tick.settings_record_failed", error_type=type(exc).__name__)
        digest = overrides = None
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status, summary_json, settings_hash,"
        " settings_overrides_json) VALUES (?, ?, 'running', ?, ?, ?)",
        [tick_id, started, owner, digest, overrides],
    )


def _table_columns(state: SqliteState, table: str) -> set[str]:
    return {r["name"] for r in state.sql(f"PRAGMA table_info({table})")}


def _failed_notification(error: BaseException, tick_id: str, as_of: date) -> Notification:
    return Notification(
        level="error",
        title="trading run failed",
        message=f"{type(error).__name__}: {error}",
        fields={"tick_id": tick_id, "as_of": as_of.isoformat(), "status": "error"},
    )


def _default_book_failure(plan: TickPlan, result: TickResult) -> Exception | None:
    """What stopped the default book when it is the only one: the run then
    fails for the person or the schedule that started it. It fails at the
    end, once the model books, the signals and the hooks had their day."""
    if len(plan.books) != 1:
        return None
    [book], [outcome] = plan.books, result.portfolios
    if not (book.legacy or book.portfolio_id == DEFAULT_PORTFOLIO_ID):
        return None
    return outcome.failure


def _partial_notification(result: TickResult, as_of: date) -> Notification:
    """The operator alert of a partial tick: the books that failed with
    their errors (TO-12), and those whose orders raised at the broker."""
    failed = {
        b.portfolio_id: f"{b.summary.get('error_type', 'Error')}: {b.summary.get('error', '')}"
        for b in result.portfolios
        if b.status == "error"
    }
    partial = [b for b in result.portfolios if b.status == "partial"]
    raised = [b.portfolio_id for b in partial if b.read_error is None]
    unread = [b.portfolio_id for b in partial if b.read_error is not None]
    parts = [f"book {pid} failed: {err}" for pid, err in failed.items()]
    parts += [f"the account of book {pid} could not be read after its orders" for pid in unread]
    if raised or not parts:
        parts.append("one or more orders raised at the broker; see logs")
    fields: dict[str, Any] = {
        "tick_id": result.tick_id,
        "as_of": as_of.isoformat(),
        "status": result.status,
    }
    if failed:
        fields["failed_portfolios"] = failed
    if raised:
        fields["broker_errors_in"] = raised
    if unread:
        fields["accounts_unread"] = unread
    return Notification(
        level="warning",
        title="trading run partially failed",
        message="; ".join(parts),
        fields=fields,
    )


# ---- the tick ----------------------------------------------------------------


_SIGNAL_LIMIT = "signal_timeout_seconds"
_BOOK_LIMIT = "book_timeout_seconds"


@dataclass
class _TickRun:
    """What every book of one tick shares."""

    state: SqliteState
    lake: DuckDBLake
    registry: StrategyRegistry
    settings: TickSettings
    as_of: date
    dry_run: bool
    tick_id: str
    log: Any
    notifier: Notifier | None
    broker_factory: BrokerFactory | None
    plan: TickPlan
    #: A dry run's reader of each book's decided orders.
    order_sink: OrderSink | None
    #: The ledger tables carry ``portfolio_id`` (accounts schema).
    scoped: bool
    signals: SignalSet
    pool: StrategyPool
    #: Ids of the strategies that are ``active`` right now (auto needs one).
    active: frozenset[str] = frozenset()
    #: Every registered strategy's status right now.
    statuses: Mapping[str, str] = field(default_factory=dict)
    #: Tickers the second-source price check held on this day (roadmap
    #: 23.6): not buyable, closes still go out.
    price_holds: frozenset[str] = frozenset()
    #: REQ-DATA-LOSS-7: strategies whose index membership, fundamentals or
    #: calendars are past their set age, with those kinds. They open
    #: nothing new, their exits go on.
    data_stale: Mapping[str, tuple[DataKind, ...]] = field(default_factory=dict)
    #: The time limit of the phase running now (REQ-PORT-TICK-10).
    deadline: TickDeadline | None = None
    _shadow: SignalSet | None = None
    _shadow_error: Exception | None = None
    _vols: dict[str, float] | None = None
    _pit: PitSession | None = None
    _not_trading: dict[str, NotTrading] = field(default_factory=dict)
    _judged: set[str] = field(default_factory=set)

    def not_trading(self, book: PriceBook) -> dict[str, NotTrading]:
        """REQ-LEAD-BRK-14: the names with a fresh price in ``book`` that no
        longer trade: not buyable, closes still go out. Each name is judged
        once per tick. A read that fails holds nothing and is logged."""
        new = book.fresh - self._judged
        if new:
            try:
                daily = fetched_every_evening(self.lake, self.settings.fetched_daily, self.as_of)
                found = find_not_trading(
                    self.lake, new, self.as_of, daily=daily, last_dates=book.last_dates
                )
            except TickTimeoutError:
                raise
            except Exception as exc:
                self.log.warning("tick.not_trading_unreadable", error=str(exc))
                return {}
            self._judged |= new
            self._not_trading.update(found)
            if found:
                self.log.info("tick.not_trading", tickers=sorted(found))
        return {t: n for t, n in self._not_trading.items() if t in book.fresh}

    def buyable(self, book: PriceBook) -> frozenset[str]:
        """The tickers of ``book`` any book of this run may buy, one that
        trades or a model book: a fresh close, the bar of the due session,
        no hold by the day's price check, and a name that still trades."""
        held = self.price_holds | set(self.not_trading(book))
        return _buyable(book, self.settings.bars_due) - held

    def check_time(self) -> None:
        """Raise ``TickTimeoutError`` when the running phase is past its limit."""
        if self.deadline is not None:
            self.deadline.check()

    @contextmanager
    def limited(self, seconds: float, what: str, setting: str) -> Iterator[None]:
        """Bound the lake reads and the decisions of the block."""
        with TickDeadline(self.lake, seconds, what, setting) as deadline:
            self.deadline = deadline
            try:
                yield
            finally:
                self.deadline = None

    def shadow_signals(self) -> SignalSet:
        """Shadow strategies scored once per tick (raises what the scoring
        raised, every time it is asked)."""
        if self._shadow is None and self._shadow_error is None:
            try:
                self._shadow = Ranker(
                    registry=self.registry,
                    lake=self.lake,
                    universe=self.settings.universe,
                    threshold=self.settings.threshold,
                    status="shadow",
                    workers=self.settings.scoring_workers,
                    min_parallel_estimates=self.settings.parallel_min_estimates,
                    universe_id=self.settings.universe_id,
                    costs=self.settings.costs,
                    check=self.check_time,
                    session=self.pit_session(),
                    own=self.settings.own_lists,
                ).score(as_of=self.as_of)
            except Exception as exc:
                self._shadow_error = exc
            else:
                self.pool.add(self._shadow)
        if self._shadow_error is not None:
            raise self._shadow_error
        assert self._shadow is not None
        return self._shadow

    def all_signals(self) -> SignalSet:
        """Active signals plus shadow ones (when they could be scored)."""
        try:
            return self.signals.merged(self.shadow_signals())
        except Exception as exc:
            self.log.error("tick.shadow_signals_failed", error=str(exc))
            return self.signals

    def require_scoring(self, strategy_ids: Sequence[str]) -> None:
        """Raise the timeout that stopped the trial scoring when one of
        ``strategy_ids`` depends on it: a stopped scoring must never read
        as "no opinion", which would sell the holdings."""
        error = self._shadow_error
        if isinstance(error, TickTimeoutError) and any(
            self.statuses.get(s) == "shadow" for s in strategy_ids
        ):
            raise error

    def vols(self, tickers: Sequence[str]) -> dict[str, float]:
        """Annual volatilities from daily history up to ``as_of``."""
        if self._vols is None:
            universe = sorted({*self.settings.names(), *tickers})
            history = load_history(self.lake, universe, self.as_of, bars=_VOL_HISTORY_BARS)
            self._vols = vols_from_history(history)
        missing = [t for t in tickers if t not in self._vols]
        if missing:
            history = load_history(self.lake, missing, self.as_of, bars=_VOL_HISTORY_BARS)
            self._vols.update(vols_from_history(history))
        return self._vols

    def pit_session(self) -> PitSession:
        """The tick's one point-in-time session: every ranker and every book
        reads through it, so each series is read once per tick (P12, plan
        rows 1 and 30). It lists the names the tick was asked for."""
        if self._pit is None:
            self._pit = _pit_session(self.settings, self.lake, self.as_of)
        return self._pit

    def market_history(
        self, tickers: Collection[str], lookback: int
    ) -> portfolio_returns.MarketHistory:
        """Daily returns up to ``as_of`` through one point-in-time session
        per tick, so every book reads each ticker's bars once (P12)."""
        view = self.pit_session().at(self.as_of, decision_interval=Interval.DAY_1)
        return portfolio_returns.market_history(view, tickers, lookback=lookback)


def _pit_session(settings: TickSettings, lake: DuckDBLake, as_of: date) -> PitSession:
    """The tick's session. It lists the names the tick's strategies see, what
    a lab run over the same universe lists (REQ-PORT-TICK-25), never the
    whole lake (P49)."""
    ranked: Sequence[str] = ()
    if settings.ranked_universe:
        try:
            ranked = resolve_tick_universe(lake, settings.ranked_universe, as_of)
        except KeyError:  # a stored universe with no members yet
            _log.warning("tick.ranked_universe_empty", universe_id=settings.ranked_universe)
    traded = [*settings.universe, *ranked]
    return PitSession(lake, listed=listed_tickers(traded, settings.benchmark), traded=traded)


def _priced_names(state: SqliteState, settings: TickSettings, plan: TickPlan) -> set[str]:
    """Every name the tick may buy: the universes, the strategies' own lists
    and the waiting orders."""
    names = set(settings.names())
    for book in plan.books:
        names.update(book.spec.universe or ())
    waiting = state.sql(
        "SELECT DISTINCT ticker FROM orders WHERE status IN ('pending', 'partially_filled')"
    )
    return names | {str(r["ticker"]) for r in waiting}


def _run_tick_body(
    state: SqliteState,
    lake: DuckDBLake,
    registry: StrategyRegistry,
    settings: TickSettings,
    as_of: date,
    dry_run: bool,
    *,
    tick_id: str,
    log: Any,
    notifier: Notifier | None,
    broker_factory: BrokerFactory | None,
    plan: TickPlan,
    order_sink: OrderSink | None = None,
) -> TickResult:
    scoped = _ledger_scoped(state)
    if not scoped and any(not b.legacy for b in plan.books):
        raise ValueError("portfolio books need the accounts schema; run `stonks db init`")

    clock = _PhaseClock()
    if settings.own_lists is None:
        only = settings.universe if settings.scoped else None
        settings = replace(settings, own_lists=own_lists(registry, lake, as_of, tickers=only))
    settings = settings.with_market_taxes(lake, _priced_names(state, settings, plan), as_of)
    pit = _pit_session(settings, lake, as_of)
    # 1. signal phase: every active strategy scored once.
    with TickDeadline(
        lake, settings.signal_timeout_seconds, "scoring the strategies", _SIGNAL_LIMIT
    ) as deadline:
        signals = Ranker(
            registry=registry,
            lake=lake,
            universe=settings.universe,
            threshold=settings.threshold,
            workers=settings.scoring_workers,
            min_parallel_estimates=settings.parallel_min_estimates,
            allow_short=any(b.spec.allow_short for b in plan.books),
            universe_id=settings.universe_id,
            costs=settings.costs,
            check=deadline.check,
            session=pit,
            own=settings.own_lists,
        ).score(as_of=as_of)
    pool = StrategyPool(registry, lake, costs=settings.costs)
    pool.add(signals)
    run = _TickRun(
        state=state,
        lake=lake,
        registry=registry,
        settings=settings,
        as_of=as_of,
        dry_run=dry_run,
        tick_id=tick_id,
        log=log,
        notifier=notifier,
        broker_factory=broker_factory,
        plan=plan,
        order_sink=order_sink,
        scoped=scoped,
        signals=signals,
        pool=pool,
        statuses=(statuses := {h.id: h.status for h in registry.list_all()}),
        active=frozenset(sid for sid, st in statuses.items() if st == "active"),
        price_holds=_price_holds(state, as_of),
        data_stale=_data_stale(lake, registry, settings, as_of),
        _pit=pit,
    )
    _expect_consumers(run)
    if _needs_shadow_signals(run):
        # scored here, so a book's time limit covers the book alone
        with run.limited(
            settings.signal_timeout_seconds, "scoring the strategies on trial", _SIGNAL_LIMIT
        ):
            run.all_signals()
    clock.lap("signals")

    # 2. portfolio phase: one book at a time, each in its own transactions.
    results: list[BookResult] = []
    single = len(plan.books) == 1
    for book in plan.books:
        started_at = _iso_now()
        book_clock = perf_counter()
        try:
            with run.limited(settings.book_timeout_seconds, "the portfolio run", _BOOK_LIMIT):
                outcome = _run_book(run, book)
        except Exception as exc:
            # one book's failure never costs the others, the model books or
            # the signals their day (see _default_book_failure)
            log.error(
                "tick.portfolio_failed",
                portfolio_id=book.portfolio_id,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            outcome = BookResult(
                portfolio_id=book.portfolio_id,
                status="error",
                winner_strategy_id=None,
                orders_placed=0,
                fills=0,
                summary={"error": str(exc), "error_type": type(exc).__name__},
                failure=exc,
            )
            outcome = _pause_on_broker_error(run, book, outcome, exc)
        else:
            if outcome.status == "partial":
                outcome = _pause_on_broker_error(
                    run, book, outcome, outcome.read_error or "an order raised at the broker"
                )
        outcome = _pause_inactive_auto(run, book, outcome)
        outcome = replace(
            outcome,
            summary={**outcome.summary, **limits_entry(state, applied_limits(book.spec))},
        )
        results.append(outcome)
        _record_portfolio_run(run, book, outcome, started_at)
        clock.book(book.portfolio_id, perf_counter() - book_clock)
    clock.lap("portfolios")

    # 3. model books, strictly after the real ledgers committed, then hooks.
    with run.limited(settings.signal_timeout_seconds, "the test books", _SIGNAL_LIMIT):
        shadow_summary = _shadow_phase(run)
    _alert_unscored(run)
    with run.limited(settings.book_timeout_seconds, "the daily checks", _BOOK_LIMIT):
        _record_signal_phase(run)
        notify_signals = _notify_signals(run)
        clock.lap("models")
        hook_summary = run_tick_hooks(
            TickHookContext(
                state=state,
                lake=lake,
                tick_id=tick_id,
                as_of=as_of,
                dry_run=dry_run,
                signals=signals,
                portfolios={r.portfolio_id: r.summary for r in results},
                notify_signals=notify_signals,
                settings=settings,
                registry=registry,
            ),
            log,
        )

    status = _tick_status(results)
    if single:
        [only] = results
        # the book's keys sit at the top level; name whose they are, so
        # readers see them only for their own portfolio (AS-02)
        summary = {"portfolio_id": only.portfolio_id, **only.summary}
        winner = only.winner_strategy_id
    else:
        summary = {
            "portfolios": {r.portfolio_id: {"status": r.status, **r.summary} for r in results},
            "orders_placed": sum(r.orders_placed for r in results),
            "fills": sum(r.fills for r in results),
        }
        winner = None
    summary.update(shadow_summary)
    summary.update(hook_summary)
    summary.update(_run_facts(settings, dry_run, lake))
    if status == "noop":
        # REQ-PORT-CON-18: a first-time user's empty book is a calm day
        failed = any(r.summary.get("reason") == "not_scored" for r in results)
        summary.setdefault("decision", NOT_SCORED if failed else NOTHING_TO_TRADE)
    note = prices_job_note(state, as_of)
    if note is not None:
        summary["prices_job"] = note
        log.warning("tick.prices_job_late", note=note)
    clock.lap("hooks")
    timings = clock.summary(settings.budget_seconds)
    summary["timings"] = timings
    _close_tick(state, tick_id, status=status, summary=summary)
    if timings["over_budget"] and not dry_run:
        _alert_over_budget(notifier, tick_id, as_of, timings, log)
    if status == "noop":
        log.info("tick.noop", reason=summary.get("reason"))
    return TickResult(
        tick_id=tick_id,
        status=status,
        winner_strategy_id=winner,
        orders_placed=sum(r.orders_placed for r in results),
        fills=sum(r.fills for r in results),
        portfolios=tuple(results),
        dry_run=dry_run,
        broker_mode=_broker_mode(settings),
    )


class _PhaseClock:
    """Wall time per tick phase and per book (REQ-PORT-TICK-21)."""

    def __init__(self) -> None:
        self._start = self._mark = perf_counter()
        self.phases: dict[str, float] = {}
        self.books: dict[str, float] = {}

    def lap(self, phase: str) -> None:
        now = perf_counter()
        self.phases[phase] = round(now - self._mark, 3)
        self._mark = now

    def book(self, portfolio_id: str, seconds: float) -> None:
        self.books[portfolio_id] = round(seconds, 3)

    def summary(self, budget_seconds: float) -> dict[str, Any]:
        total = round(perf_counter() - self._start, 3)
        return {
            "total_seconds": total,
            "budget_seconds": budget_seconds,
            "over_budget": total > budget_seconds,
            "phases": dict(self.phases),
            "books": dict(self.books),
        }


def _alert_over_budget(
    notifier: Notifier | None, tick_id: str, as_of: date, timings: Mapping[str, Any], log: Any
) -> None:
    """The one admin alert of a tick that ran over its budget, naming the
    slowest phase and book."""
    phases: Mapping[str, float] = timings["phases"]
    books: Mapping[str, float] = timings["books"]
    slow_phase = max(phases, key=lambda k: phases[k]) if phases else None
    slow_book = max(books, key=lambda k: books[k]) if books else None
    minutes = timings["total_seconds"] / 60.0
    budget = timings["budget_seconds"] / 60.0
    parts = [f"The trading run took {minutes:.1f} minutes, over its {budget:.0f} minute budget."]
    if slow_phase is not None:
        parts.append(f"Slowest phase: {slow_phase} ({phases[slow_phase]:.0f} s).")
    if slow_book is not None:
        parts.append(f"Slowest book: {slow_book} ({books[slow_book]:.0f} s).")
    log.warning("tick.over_budget", total_seconds=timings["total_seconds"], phase=slow_phase)
    _safe_notify(
        notifier,
        Notification(
            level="warning",
            title="trading run over its time budget",
            message=" ".join(parts),
            fields={
                "tick_id": tick_id,
                "as_of": as_of.isoformat(),
                "total_seconds": timings["total_seconds"],
                "budget_seconds": timings["budget_seconds"],
            },
        ),
        log,
    )


def _record_decisions(
    run: _TickRun, portfolio_id: str, decisions: list[TickerDecision] | None
) -> None:
    """Store why each ticker did or did not trade (roadmap 23.7). A real
    tick only, and a failure here never fails the tick. ``None``: the
    explanation failed, so there is nothing to store."""
    cfg = run.settings.decisions
    if run.dry_run or not cfg.enabled or decisions is None:
        return
    try:
        _store_decisions(
            run.state,
            tick_id=run.tick_id,
            portfolio_id=portfolio_id,
            as_of=run.as_of,
            decisions=decisions,
        )
        prune_decisions(run.state, before=run.as_of - timedelta(days=cfg.keep_days))
    except Exception as exc:  # the explanation is a nicety, the trade is not
        _log.warning("tick.decisions_failed", portfolio_id=portfolio_id, error=repr(exc))


def _broker_mode(settings: TickSettings) -> BrokerMode:
    assert settings.broker_mode is not None  # resolved in __post_init__
    return settings.broker_mode


def _run_facts(settings: TickSettings, dry_run: bool, lake: Any) -> dict[str, Any]:
    """The summary keys that say how the tick ran: a dry run or not, whose
    money its default book traded, and the backup its lake was restored
    from, if it ever was (REQ-DATA-GOV-7)."""
    facts: dict[str, Any] = {"dry_run": dry_run, "broker_mode": _broker_mode(settings)}
    try:
        restore = restore_of(lake)
    except Exception as exc:  # a note about the data never fails a tick
        _log.warning("tick.lake_restore_unknown", error=str(exc))
        restore = None
    if restore is not None:
        facts["lake_restore"] = restore
    return facts


def _tick_status(results: Sequence[BookResult]) -> TickStatus:
    if len(results) == 1:
        return results[0].status
    if any(r.status in ("error", "partial") for r in results):
        return "partial"
    if all(r.status == "noop" for r in results):  # also: no book to trade
        return "noop"
    return "ok"


def trades_live(book: TickBook, settings: TickSettings) -> bool:
    """The book trades at an external broker (today only the default
    portfolio, through ``[brokers].kind``)."""
    return book.portfolio_id == DEFAULT_PORTFOLIO_ID and settings.broker_kind != "simulated"


def book_strategies(
    book: TickBook,
    scored: Sequence[str],
    settings: TickSettings,
    active: Collection[str] | None = None,
) -> list[str]:
    """The strategies whose signals a book trades. The legacy book trades
    every scored (active) strategy. A subscription book trades its paper,
    approve and auto subscriptions, except at a live broker, where only
    approve and auto ones place orders: paper money must never reach a real
    account. An approve or auto subscription trades only while its strategy
    is ``active`` (BE-01; ``active`` names them, ``None`` skips the check).
    A strategy that stopped with its owner asked about its positions
    (``book.stopped``) decides nothing."""
    if book.legacy or book.spec.strategy_weights is None:
        return list(scored)
    live = trades_live(book, settings)
    modes = book.spec.strategy_modes

    def at_broker(s: str) -> bool:
        mode = modes.get(s)
        return mode is not None and mode.trades_live

    return [
        s
        for s, w in book.spec.strategy_weights.items()
        if w > 0
        and s not in book.stopped
        and (not live or at_broker(s))
        and (active is None or not at_broker(s) or s in active)
    ]


def inactive_auto(book: TickBook, active: Collection[str]) -> list[str]:
    """Strategies of ``book``'s auto subscriptions that are not active."""
    if book.legacy or book.spec.strategy_weights is None:
        return []
    modes = book.spec.strategy_modes
    return sorted(s for s in book.spec.strategy_weights
                  if (m := modes.get(s)) is not None and m.trades_live
                  and s not in active)  # fmt: skip


def _book_strategies(run: _TickRun, book: TickBook) -> list[str]:
    return book_strategies(book, run.signals.strategy_ids, run.settings, run.active)


def _needs_shadow_signals(run: _TickRun) -> bool:
    wanted = {s for b in run.plan.books if not b.legacy for s in _book_strategies(run, b)}
    wanted |= {s.strategy_id for s in run.plan.notify}
    return bool(wanted - set(run.signals.strategy_ids))


def _not_scored(
    run: _TickRun, signals: SignalSet, strategy_ids: Sequence[str]
) -> dict[str, ScoreFailure]:
    """What ``strategy_ids`` could not score today. One that is missing from
    the signals altogether (the scoring of the strategies on trial broke) is
    a failure too, never "no opinion". A retired one is not scored on
    purpose, and its holdings follow their own rule."""
    out = {sid: signals.unscored[sid] for sid in strategy_ids if sid in signals.unscored}
    for sid in strategy_ids:
        if (
            sid not in signals.scores
            and sid not in out
            and run.statuses.get(sid) in ("active", "shadow")
        ):
            out[sid] = ScoreFailure("the strategy was not scored")
    return out


def _expect_consumers(run: _TickRun) -> None:
    """Declare how many consumers will decide with each strategy, so the
    pool copies a strategy before its first decision when others follow."""
    for book in run.plan.books:
        for sid in _book_strategies(run, book):
            run.pool.expect(sid)
    if run.dry_run or not run.settings.shadow_enabled:
        return
    for handle in run.registry.list_all(status="shadow"):
        run.pool.expect(handle.id)
    if run.settings.model_books == "all":
        for sid in run.signals.scores:
            run.pool.expect(sid)


def _gate_stopped_strategies(
    stopped: set[str],
    gate: str,
    proposed: list[Order],
    decisions: Any,
    log: Any,
) -> tuple[list[Order], Any]:
    """Drop the opening orders of ``stopped`` strategies, keep their exits,
    and mark their decisions as held by ``gate``."""
    if not stopped or not proposed:
        return proposed, decisions
    before = {o.ticker for o in proposed}
    kept, dropped = gate_stopped(proposed, stopped)
    if dropped:
        log.warning(
            "tick.strategy_stopped",
            gate=gate,
            strategies=sorted(stopped),
            tickers=sorted({o.ticker for o in dropped}),
        )
    if decisions is not None:
        decisions = mark_decisions(
            decisions,
            before - {o.ticker for o in kept},
            "halt",
            {"halt": "buys", "gate": gate},
        )
    return kept, decisions


def _run_book(run: _TickRun, book: TickBook) -> BookResult:
    state, lake, settings, as_of, log = run.state, run.lake, run.settings, run.as_of, run.log
    tick_id, dry_run = run.tick_id, run.dry_run
    portfolio_id = book.portfolio_id
    scope = portfolio_id if run.scoped else None
    log = log.bind(portfolio_id=portfolio_id) if not book.legacy else log
    universe = (
        list(book.spec.universe)
        if book.spec.universe is not None
        else settings.names(_book_strategies(run, book))
    )
    is_default = portfolio_id == DEFAULT_PORTFOLIO_ID

    # 2. prepare the portfolio, then price the universe plus every holding:
    #    a held ticker outside the universe must still be marked and sellable.
    #    An external broker (opt-in, e.g. Alpaca) is the source of truth: sync
    #    its order statuses and fills into the ledger first, then read the
    #    portfolio from the account.
    external = trades_live(book, settings)
    connection = book.spec.broker == "connection" and not external
    if connection and book.mode == "auto" and run.plan.traders and book.account:
        external = True
    elif connection:
        log.warning("tick.portfolio_skipped", reason="no_connection_broker")
        return BookResult(
            portfolio_id=portfolio_id,
            status="noop",
            winner_strategy_id=None,
            orders_placed=0,
            fills=0,
            summary={"reason": "no_connection_broker"},
        )
    factory = run.broker_factory if is_default else None
    broker: Broker | None = None
    if external:
        if connection:
            assert run.plan.traders is not None and book.account is not None
            broker = run.plan.traders(book.account)
        elif factory is None:
            raise ValueError(
                f"broker_kind={settings.broker_kind!r} needs a broker_factory "
                "(build it with production.settings_builder.build_tick_runtime)"
            )
        else:
            broker = factory(Portfolio(cash=0.0))
        if not isinstance(broker, OrderStateSource):
            raise TypeError(
                f"broker_kind={settings.broker_kind!r}: the broker must look orders up by "
                "client id (OrderStateSource) so crashed submissions can be reconciled"
            )
        if not dry_run:
            # 19.8: the startup reconciliation gate. Every open order is
            # synced by client id first; while one stays ``unknown`` (a
            # submit with no answer) the book decides nothing.
            pre = startup_reconcile(broker, state, portfolio_id=portfolio_id)
            log.info(
                "tick.reconciled",
                orders_checked=pre.summary.orders_checked,
                fills_inserted=pre.summary.fills_inserted,
            )
            # REQ-EXEC-ORD-7: the lake is open here, so fees in another
            # currency get the FX rate of their day.
            stamp_fee_rates(state, lake_rates(lake), portfolio_id=portfolio_id)
            if pre.unresolved:
                return _unreconciled(run, book, pre.unresolved)
            if tickets_recorded(state):
                # sent tickets follow their orders (filled, unfilled, ...)
                from stonks.options.live.notices import option_ticket_notices

                with option_ticket_notices(state):
                    sync_submitted(state, now=datetime.now(UTC))
        portfolio = broker.fetch_portfolio()
    else:
        portfolio = _load_or_seed_portfolio(
            state, initial_cash=book.spec.initial_cash, portfolio_id=scope
        )

    # 2b. corporate actions since the stored snapshot, before anything sizes.
    #     Derived from the snapshot's as_of, so persisted exactly when this
    #     tick's snapshot is (see production.corporate_actions).
    since = _latest_snapshot_as_of(state, portfolio_id=scope)
    working = _working_orders(state, scope)
    actions = load_corporate_actions(lake, [*held_tickers(portfolio.positions), *working.values()])
    applied = []
    plan: CorporateActionPlan | None = None
    events: PlanRun | None = None
    if scope is not None and ledger_enabled(state):
        # the per-portfolio ledger: by ex-date, once, late rows included (TO-05)
        plan = plan_corporate_actions(state, lake, actions, portfolio_id=scope, as_of=as_of)
        if not external:
            events = PlanRun(portfolio, plan, withholding_rate=settings.dividend_withholding_rate)
        for event in plan.deferred:
            log.warning("tick.corporate_action_deferred", **event_as_dict(event))
        if plan.deferred and not dry_run:
            # Admins never see holdings: the operator alert counts the
            # events, the owner's alert names them (the log line above
            # keeps the detail for the operator's logs).
            _safe_notify(
                run.notifier,
                Notification(
                    level="warning",
                    title="corporate actions deferred",
                    message="no bar on or after the ex-date yet; applied once it is stored",
                    fields={
                        "tick_id": tick_id,
                        "as_of": as_of.isoformat(),
                        "events": len(plan.deferred),
                    },
                ),
                log,
            )
            _alert_owner(
                run,
                portfolio_id,
                category="system",
                title="Corporate actions deferred",
                body=(
                    "No bar on or after the ex-date yet, applied once it is stored: "
                    + name_some(
                        f"{e.ticker} {event_as_dict(e)['kind']} {e.ex_date.isoformat()}"
                        for e in plan.deferred
                    )
                ),
                key=f"ca_deferred:{portfolio_id}:{as_of.isoformat()}",
            )
    elif not external:
        applied = apply_corporate_actions(
            portfolio,
            actions,
            since=since,
            as_of=as_of,
            withholding_rate=settings.dividend_withholding_rate,
        )

    # The splits this book's shares have been through: a simulated book has
    # not taken a deferred one yet, a broker's account has.
    splits = actions if external or plan is None else actions.without(plan.deferred)

    # P21: a paper book's orders decided at an earlier close fill now, at
    # the next session's open, as in a backtest. The next decision replaces
    # whatever did not fill (production.paper_fills). After a gap the events
    # and the fills are taken in date order.
    deferred = not external and settings.paper_fills == "next_open"
    paper = PaperSweep()
    if deferred:
        paper = sweep_paper_orders(
            state,
            lake,
            portfolio,
            portfolio_id=scope,
            as_of=as_of,
            make_broker=lambda held_now: _paper_broker(held_now, settings, book),
            actions=splits,
            hold=_halt_hold(state, as_of, book),
            before_day=events.through if events is not None else None,
        )
        working = {cid: t for cid, t in working.items() if cid not in paper.settled}
    paper_summary = paper.as_dict()
    if events is not None:
        applied = events.finish()
    for record in applied:
        log.info("tick.corporate_action", **record_as_dict(record))
    corporate_summary: dict[str, Any] = (
        {"corporate_actions": [record_as_dict(r) for r in applied]} if applied else {}
    )
    if plan is not None and plan.deferred:
        corporate_summary["deferred_corporate_actions"] = [event_as_dict(e) for e in plan.deferred]

    # 19.10: protective stops. A simulated book's working stops fill from
    # the bars since they were placed, before anything decides (the stop
    # fills and the orders are recorded with this run's snapshot).
    stops_on = run.scoped and stops_recorded(state)
    stop_settings = book_settings(book.spec.risk, book.spec.risk_overrides)
    stop_fills: list[tuple[Order, Fill]] = []
    if stops_on and not external:
        stop_fills = sweep_paper_stops(
            state,
            lake,
            portfolio,
            portfolio_id=portfolio_id,
            as_of=as_of,
            actions=splits,
            make_broker=settings.simulated_costs.build_broker,
        )
        for order, fill in stop_fills:
            log.info("tick.stop_filled", client_id=order.client_id, price=fill.price)

    persisted: int | None = None

    def persist_corporate_actions() -> int:
        """Record the handled events and split-adjust the working orders,
        once per run. A simulated book calls it inside the transaction that
        writes this tick's snapshot, before its stops are synced: a stop
        left at the old price would sell the new shares at once.
        Returns how many rows changed (a noop tick then still snapshots)."""
        nonlocal persisted
        if persisted is None:
            now = _iso_now()
            if plan is None:
                persisted = adjust_working_orders(
                    state, list(working), actions, since=since, as_of=as_of, now=now
                )
            else:
                record_plan(
                    state,
                    plan,
                    applied,
                    portfolio_id=portfolio_id,
                    tick_id=tick_id,
                    as_of=as_of,
                    now=now,
                )
                persisted = len(plan.due) + adjust_orders_for_splits(
                    state, list(working), plan.splits, now=now
                )
        return persisted

    if external and plan is not None and not dry_run:
        # the account shows the events already, so no snapshot has to agree
        with state.transaction():
            persist_corporate_actions()

    held = held_tickers(portfolio.positions)
    book_prices = load_prices(
        lake,
        universe,
        held,
        as_of,
        max_staleness_days=settings.max_price_staleness_days,
    )
    prices = book_prices.prices
    real_money = trades_real_money(get_stage(state, portfolio_id)) or (
        is_default and settings.broker_mode == "live"
    )
    vendor = (
        # REQ-DATA-LOSS-2: real money opens only on its own source's bars
        watch_book(
            lake,
            [*universe, *held],
            settings.live.price_sources,
            SYSTEM_CLOCK.now(),
            state=state,
            as_of=as_of,
        )
        if real_money
        else None
    )
    # BE-02: a connected account may hold the user's own positions. The auto
    # book decides and sizes on what it owns (its fill ledger) and never
    # trades the rest; the snapshot still marks the whole account.
    account = portfolio
    external_holdings: dict[str, float] = {}
    if connection:
        owned = owned_positions(state, portfolio_id, splits, on=as_of)
        portfolio, external_holdings = managed_view(account, owned)
        held = held_tickers(portfolio.positions)
        if external_holdings:
            log.info("tick.external_holdings", tickers=sorted(external_holdings))
    manual_holdings: dict[str, float] = {}
    if scope is not None and not connection:
        # Roadmap 20.1: what a person bought by hand is theirs, in a
        # simulated book and in the default portfolio's account at an
        # external broker alike. Strategies decide and size without it and
        # never trade it; the snapshot puts it back (at a broker the
        # snapshot is the whole account).
        manual = manual_positions(state, portfolio_id, splits, on=as_of)
        if manual:
            portfolio, manual_holdings = strip_holdings(account, manual)
            external_holdings = dict(manual_holdings)
            held = held_tickers(portfolio.positions)
            log.info("tick.manual_holdings", tickers=sorted(manual_holdings))
    engine_sleeve = settings.engine_sleeves.get(portfolio_id)
    engine_holdings: dict[str, float] = {}
    if engine_sleeve:
        # ADV10: the engine book's tickers are its own; this book neither
        # sizes on them nor trades them, and the snapshot puts them back
        portfolio, engine_holdings = strip_holdings(
            portfolio, {t: q for t, q in portfolio.positions.items() if t in engine_sleeve}
        )
        external_holdings = {**external_holdings, **engine_holdings}
        held = held_tickers(portfolio.positions)
        log.info("tick.engine_sleeve", tickers=sorted(engine_sleeve))

    #: REQ-PORT-CON-19, PNL-18: a book at a real broker holds its cash in
    #: its own currency, so it is sized and valued in it. The simulated
    #: ledger settles fills in the instrument's currency (one unit).
    book_currency = book.spec.currency if external else None

    def snapshot_marks(marks: Mapping[str, float]) -> dict[str, float]:
        """The marks a snapshot values the book at, in its own currency."""
        if not book_currency:
            return dict(marks)
        return _book_marks(run, book_currency, marks)

    def own_view(held_now: Portfolio) -> dict[str, float]:
        """The positions of an account at a real broker that are the book's
        own (its fills explain them), never the owner's manual ones."""
        owned = owned_positions(state, portfolio_id, splits, on=as_of)
        view, _ = managed_view(held_now, owned)
        return dict(view.positions)

    stops_wanted = enabled_settings(book.spec.risk, book.spec.risk_overrides)

    def stop_bars(positions: Mapping[str, float]) -> StopBars | None:
        """What a simulated book's stops read from the lake. Read before the
        transaction that writes them: every other writer of the state
        database waits for that one to end."""
        if not stops_on or dry_run or not stops_wanted:
            return None
        window = max(s.atr_window for s in stops_wanted)
        return read_stop_bars(lake, held_tickers(positions), as_of, window)

    def sync_stops(
        positions: Mapping[str, float],
        verdict: Any,
        bars: StopBars | None = None,
        unsure: Collection[str] = (),
    ) -> dict[str, Any]:
        """Place, resize and cancel this book's protective stops for its
        own ``positions`` (19.10). At a real broker the stops are sent now.
        A simulated book writes them to the ledger, so call it inside the
        transaction that writes the snapshot, after this run's fills, with
        the :func:`stop_bars` read before it. A position in ``unsure`` (an
        order may have changed it since ``positions`` was read) keeps the
        stop it has."""
        if not stops_on or dry_run:
            return {}
        if not stops_wanted and not load_working_stops(state, portfolio_id, splits, on=as_of):
            return {}
        if verdict is not None and verdict.halt == "all":
            return {"stops": {"paused": "a halt holds new orders"}}
        stop_plan = plan_book(
            state,
            lake if external else None,
            portfolio_id=portfolio_id,
            positions=positions,
            settings_for=stop_settings,
            as_of=as_of,
            actions=splits,
            tick_id=tick_id,
            unsure=frozenset(unsure),
            unsure_why=ACCOUNT_UNREAD,
            bars=bars,
        )
        if stop_plan.empty and not stop_plan.unprotected:
            return {"stops": {"kept": len(stop_plan.keep)}} if stop_plan.keep else {}
        if external:
            synced = send_stop_plan(state, broker, stop_plan, portfolio_id=portfolio_id)
        else:
            synced = record_paper_plan(state, stop_plan, portfolio_id=portfolio_id)
        return {"stops": synced.as_dict()}

    def result(status: TickStatus, winner: str | None, placed: int, fills: int, summary: dict):
        return BookResult(
            portfolio_id=portfolio_id,
            status=status,
            winner_strategy_id=winner,
            orders_placed=placed,
            fills=fills,
            summary=summary,
        )

    def gate() -> Any:
        if not dry_run:
            # before the gates read the halts: a source that is back lifts its own
            sync_vendor_halt(state, portfolio_id, vendor, on=as_of)
        return run_gates(
            GateContext(
                state=state,
                as_of=as_of,
                portfolio_id=portfolio_id,
                owner_id=book.owner_id,
                dry_run=dry_run,
                policy=book.spec.risk,
                parent_portfolio_id=book.parent_id,
                fx_loader=lambda codes: load_fx_rates(lake, codes),
                prices=PriceEvidence(
                    stale=stale_positions(
                        [*held, *manual_holdings], book_prices.fresh, book_prices.last_dates
                    ),
                    vendor=vendor,
                ),
            ),
            log,
        )

    def halted(verdict: Any) -> dict[str, Any]:
        if verdict is None:
            return {}
        return {"halted": {"halt": verdict.halt, "gate": verdict.gate, "reason": verdict.reason}}

    def noop(reason: str, extra: Mapping[str, Any]) -> BookResult:
        run.check_time()  # an interrupted read must not pass for a calm day
        halt_summary: dict[str, Any] = {}
        stop_summary: dict[str, Any] = {}
        if not dry_run:
            # nothing trades, but the gates still record a breaker trip the
            # day it happens, applied events must still be persisted, and
            # positions still get (or lose) their protective stops
            verdict = gate()
            halt_summary = halted(verdict)
            if external:
                stop_summary = sync_stops(own_view(account), verdict)
            bars = None if external else stop_bars(portfolio.positions)
            marks = snapshot_marks(prices)
            with state.transaction():
                record_open_fills(state, paper, portfolio_id=scope)
                for order, fill in stop_fills:
                    _record_order(state, order, status="filled", portfolio_id=scope)
                    _record_fill(state, fill, portfolio_id=scope)
                write_as_filled(state, stop_fills)
                changed = persist_corporate_actions()
                if not external:
                    stop_summary = sync_stops(portfolio.positions, verdict, bars)
                if changed or applied or stop_fills or paper.outcomes:
                    _snapshot_portfolio(state, tick_id, account, marks, as_of, portfolio_id=scope)
        log.info("tick.portfolio_noop", reason=reason)
        return result(
            "noop",
            None,
            0,
            len(stop_fills) + paper.fills if not dry_run else 0,
            {
                "reason": reason,
                "decision": NOT_SCORED if reason == "not_scored" else NOTHING_TO_TRADE,
                **extra,
                **_bar_sessions(book_prices),
                **halt_summary,
                **corporate_summary,
                **paper_summary,
                **stop_summary,
            },
        )

    # 3. construct: the pipeline turns this book's signals into orders
    #    (decide or targets, stale buys dropped, then the risk layer).
    strategy_ids = _book_strategies(run, book)
    signal_set = run.all_signals() if _needs_shadow_signals(run) else run.signals
    run.require_scoring(strategy_ids)
    unscored = _not_scored(run, signal_set, strategy_ids)
    book_scores = signal_set.for_book(book.spec.allow_short)
    signals = {
        sid: without_sleeve(_in_universe(book_scores[sid], book.spec.universe), engine_sleeve)
        for sid in book_scores
        if sid in strategy_ids
    }
    construction = (
        settings.construction
        if book.legacy
        else ConstructionSettings.from_mapping(book.spec.construction)
    )
    asset_classes = _asset_classes(lake, [*universe, *portfolio.positions])
    not_trading = run.not_trading(book_prices)
    buyable = run.buyable(book_prices)
    if vendor is not None:
        buyable -= vendor.held_back(buyable)
    market = MarketView(
        as_of=as_of,
        prices=prices,
        buyable=buyable,
        volumes=book_prices.volumes,
        asset_classes=asset_classes,
        vols_annual=({} if construction.is_single_winner else run.vols([*universe, *held])),
    )
    if book_currency:
        # REQ-PORT-CON-19: a book at a real broker holds its cash in its own
        # currency, so it sizes in it at the rates known at as_of (prices
        # are in each instrument's major unit). The simulated ledger settles
        # fills in the instrument's currency, so a paper book keeps one unit.
        market = _with_fx(run, market, book_currency, [*universe, *account.positions])
    lookback = portfolio_returns.returns_lookback(construction)
    if lookback is not None:
        # 9.5.1: the covariance constructors read daily returns up to as_of
        # (the market's volumes, from the priced bars, feed the impact term)
        names = {t for scores in signals.values() for t in scores} | set(held)
        market = replace(market, returns_history=run.market_history(names, lookback).returns)
        if uses_style_model(construction):
            # 22.4: the style risk model reads exposures known at as_of
            exposures = safe_style_exposures(lake, sorted(names), as_of)
            market = replace(market, factor_exposures=exposures)
    # Rules that need history (W3.1) run only with a context: built when the
    # book's policy (or a strategy slice's) enables one.
    risk_context = None
    if needs_risk_context(book.spec.risk, *book.spec.risk_overrides.values()):
        risk_context = build_risk_context(
            lake,
            state,
            portfolio,
            prices,
            as_of,
            policy=book.spec.risk,
            universe=universe,
            cost_model=settings.costs,
            volumes=book_prices.volumes,
            portfolio_id=portfolio_id,
            overrides=tuple(book.spec.risk_overrides.values()),
        )
        if book.spec.allow_short:
            # the short rules read the book's own margin model and borrow
            # source, as they do in a backtest (BE-30)
            margin, borrow = short_account(book.spec.risk)
            risk_context = replace(
                risk_context, margin=margin, borrow=borrow or risk_context.borrow
            )
    #: The broker's own borrow source (19.14), read once per book.
    located: BorrowSource | None = None
    if external or settings.paper_controls:
        base = risk_context or RiskContext(
            portfolio=portfolio,
            prices=prices,
            asset_classes=asset_classes,
            policy=book.spec.risk,
            portfolio_id=portfolio_id,
            as_of=as_of,
            allow_short=book.spec.allow_short,
        )
        if not external:
            # REQ-PORT-PRE-9: the paper soak tests the order controls that
            # will guard real money
            base = replace(base, paper=paper_controls(state, portfolio_id, as_of))
        risk_context = base
    if external:
        # 19.8: a book at a real broker gives the live safeguards and the
        # account rules its live context (the account, quotes, the owner's
        # allocation, today's sent notional). They do nothing without it.
        assert risk_context is not None
        live_tickers = {t for scores in signals.values() for t in scores} | set(held)
        risk_context = replace(
            risk_context,
            live=_live_context(run, book, broker, sorted(live_tickers), external_holdings),
        )
        if book.spec.allow_short:
            # 19.14: a short book at a real broker reads borrow from the
            # broker (IBKR's locate), with the lake's borrow_rates for the
            # fee. A broker without a locate keeps the settings' source.
            located = broker_borrow_source(broker, lake)
            if located is not None:
                risk_context = replace(risk_context, borrow=located)
    if risk_context is not None and external_holdings:
        # the equity curve is the whole account's: the drawdown rules add the
        # holdings the book does not own back to today's value
        risk_context = replace(risk_context, outside_positions=dict(external_holdings))
    # REQ-FLOW-BLOCK-18: a stop counts from the price this book paid. Its
    # fills say it, the ones this run just made included.
    just_filled = [o.fill for o in paper.outcomes if o.fill] + [f for _, f in stop_fills]
    portfolio.entries = book_entries(
        lake,
        [*ledger_entry_fills(state, scope), *map(as_entry_fill, just_filled)],
        portfolio.positions,
        as_of,
        bar_dates=book_prices.bar_dates,
        actions=actions,
    )
    portfolio.price_units = price_scales(lake, list(prices))
    portfolio.last_decided = last_decided(state, portfolio_id, as_of) if run.scoped else None
    no_entry = unknown_entries(portfolio.entries)
    owners: dict[str, dict[str, float]] = {}
    if run.scoped:
        swept = [f.order_client_id for f in just_filled]
        owners = holding_shares(state, portfolio_id, portfolio.positions, as_of, just_filled=swept)
    book_input = BookInput(
        portfolio=portfolio,
        construction=construction,
        risk=book.spec.risk,
        strategy_weights=None if book.legacy else book.spec.strategy_weights,
        risk_overrides=book.spec.risk_overrides,
        prior_attribution=owners,
        costs=settings.fill_costs,
        risk_context=risk_context,
        allow_short=book.spec.allow_short,
        lots=_book_lots(settings, broker if external else None),
        currency=book_currency,
        unscored=unscored,
    )
    candidates = None if book.legacy else set(strategy_ids)

    def exit_owner() -> str | None:
        owner = _position_owner(
            state, run.registry, held, log, portfolio_id=scope, candidates=candidates
        )
        if owner is not None:
            log.info("tick.exit_decision", strategy_id=owner, held=held)
        return owner

    make_id = _client_id_fn(as_of, portfolio_id)
    pipeline = build_orders(
        signals,
        book_input,
        market,
        strategies=run.pool.checkout,
        exit_owner=exit_owner,
        client_id=make_id,
    )
    # BE-18: a retired strategy of this subscription book exits its own
    # holdings, whatever the others decided for those tickers, then its
    # subscription ends. The legacy single book keeps its old rule: holdings
    # whose owners all left active are kept (``no_active_owner``).
    members = set() if book.legacy else set(book.spec.strategy_weights or {})
    # REQ-STRAT-XA-2: one back On trial whose owner was asked is held or sold
    # the same way, and its follow stays for the owner to restart.
    retired = sorted(sid for sid in members if run.statuses.get(sid) == "retired")
    wound = sorted({*retired, *(members & set(book.stopped))})
    retired_owned: dict[str, str] = {}
    exits: list[Order] = []
    if wound and run.scoped and held:
        retired_owned = {t: sid for t, sid in _main_owners(owners, held).items() if sid in wound}
        exits = _retired_exit_orders(
            state, book, retired_owned, portfolio.positions, make_id=make_id, log=log
        )
    raw_signals = {sid: book_scores[sid] for sid in book_scores if sid in strategy_ids}
    decisions: list[TickerDecision] | None
    try:
        decisions = explain_decisions(
            raw_signals,
            signals,
            pipeline,
            portfolio,
            prices,
            universe=book.spec.universe,
            constructor=construction.method,
        )
    except Exception as exc:  # the explanation is a nicety, the trade is not
        log.warning("tick.explain_failed", error=repr(exc))
        decisions = None
    kept = still_held(pipeline.held_unscored, exits, portfolio.positions)
    not_scored = _hold_unscored(run, book, unscored, kept, log)
    if pipeline.reason is not None and not exits:
        _note_data_held(run, portfolio_id, pipeline.stale_buys)
        _record_decisions(run, portfolio_id, decisions)
        return noop(pipeline.reason, not_scored)
    winner_id = pipeline.decided_by
    if winner_id is not None and not pipeline.exit_only:
        log.info(
            "tick.winner",
            strategy_id=winner_id,
            expected_return=pipeline.winner_return,
        )
    risk_adjustments = list(pipeline.adjustments)
    slice_policy = book_input.risk_overrides.get(winner_id) if winner_id else None
    proposed = pipeline.orders
    if retired_owned:
        proposed = [o for o in proposed if o.ticker not in retired_owned] + exits
    outside: list[str] = []
    if settings.scoped:
        # the scope is the tick's tickers, even when the portfolio has its own
        # universe: the ranker scored only them (BE-03)
        allowed = set(settings.names(_book_strategies(run, book))) & set(universe)
        outside = sorted({o.ticker for o in proposed if o.ticker not in allowed})
        if outside:
            log.info("tick.outside_universe_skipped", tickers=outside)
        proposed = [o for o in proposed if o.ticker in allowed]
    if engine_sleeve:
        proposed = [o for o in proposed if o.ticker not in engine_sleeve]
    external_skipped: list[str] = []
    if external_holdings:
        proposed, external_skipped = drop_unowned_crossings(
            proposed, portfolio.positions, external_holdings
        )
        if external_skipped:
            log.warning("tick.external_holdings_skipped", tickers=external_skipped)

    held_by_data = set(pipeline.stale_buys)
    halt = gate()
    if halt is not None:
        log.warning("tick.portfolio_halted", halt=halt.halt, gate=halt.gate, reason=halt.reason)
        # A halt keeps only position-reducing orders (sells of longs, covers).
        before_halt = {o.ticker for o in proposed}
        openings = {o.ticker for o in proposed if not _reduces(o)}
        proposed = [] if halt.halt == "all" else [o for o in proposed if _reduces(o)]
        # A kill switch or a breaker would have held them anyway.
        held_by_data = held_by_data | openings if _data_halt(halt) else set()
        if decisions is not None:
            decisions = mark_decisions(
                decisions,
                before_halt - {o.ticker for o in proposed},
                "halt",
                {"halt": halt.halt, "gate": halt.gate},
            )
    # PORT5: a strategy its owner stopped in this portfolio (or in the broker
    # portfolio this paper account mirrors) opens nothing; its exits go on.
    stopped = stopped_strategies(state, (portfolio_id, book.parent_id))
    proposed, decisions = _gate_stopped_strategies(
        stopped, STRATEGY_STOP_GATE, proposed, decisions, log
    )
    # REQ-EXEC-X-11: a strategy moved back to On trial opens nothing in the
    # paper books that followed it while it was approved; its exits go on.
    demoted = demoted_strategies(state, book.subscription_ids.values()) if run.scoped else set()
    proposed, decisions = _gate_stopped_strategies(
        demoted, STRATEGY_DEMOTED_GATE, proposed, decisions, log
    )
    # REQ-DATA-LOSS-7: a strategy whose index membership, fundamentals or
    # calendars stopped updating opens nothing; its exits go on.
    proposed, decisions = _gate_stopped_strategies(
        set(run.data_stale), DATA_STALE_GATE, proposed, decisions, log
    )
    _note_data_held(run, portfolio_id, held_by_data)
    if decisions is not None:
        decisions = mark_decisions(decisions, outside, "scope")
        decisions = mark_decisions(decisions, external_skipped, "external")
    run.check_time()  # past its limit the book records and sends nothing
    _record_decisions(run, portfolio_id, decisions)

    if broker is None:
        broker = _build_broker(
            portfolio, settings, prices, as_of, factory, book_prices.volumes, asset_classes
        )
        if book.spec.allow_short and isinstance(broker, SimulatedBroker):
            # Roadmap 16.1: a short book's paper broker trades on margin, with
            # the configured borrow lists and fees (BE-30).
            broker.enable_shorts(*short_account(book.spec.risk))
    # narrowed once: this function is past pyright's flow analysis limit
    assert broker is not None
    sender = cast(Broker, broker)
    # Roadmap 16.1: a short book's paper broker charges borrow fees and debit
    # interest for the days since the stored accrual date (else the last
    # snapshot), before any order changes the positions.
    financing: list[FinancingEvent] | None = None
    if book.spec.allow_short and isinstance(broker, SimulatedBroker) and not dry_run:
        financing = broker.accrue(as_of, since=last_accrual(state, portfolio_id) or since)
        for event in financing:
            log.info("tick.financing", ticker=event.ticker, kind=event.kind, amount=event.amount)
    # Every order records its decision: price, time, context and the
    # modelled cost (BL-32, P22).
    orders_with_tick = annotate_orders(
        [replace(o, tick_id=tick_id, portfolio_id=portfolio_id) for o in proposed],
        decided_at=datetime.combine(as_of, time(), UTC),
        prices=prices,
        signals=signals,
        cost_model=settings.cost_model,
        constructor=construction.method,
        exit_only=pipeline.exit_only,
        target_weights=pipeline.target_book.weights,
        volumes=book_prices.volumes,
        asset_classes=asset_classes,
        notes=strategy_decision_notes(signal_set.instances),
        attribution=pipeline.attribution,
    )
    # REQ-DATA-GOV-5: each order links the data it used (bar session,
    # source and run, the day's price check).
    if orders_with_tick:
        priced = {
            o.ticker: book_prices.bar_dates[o.ticker]
            for o in orders_with_tick
            if o.ticker in book_prices.bar_dates
        }
        lineage = data_lineage(lake, state, priced, as_of)
        orders_with_tick = stamp_lineage(orders_with_tick, lineage)
    open_conflicts: list[dict[str, str]] = []
    if external:
        orders_with_tick, open_conflicts = _drop_open_order_conflicts(
            state, orders_with_tick, log, portfolio_id=scope
        )
        if stops_on:
            # 19.10: an exit joins its position's stop group at the broker
            orders_with_tick = tag_exits(
                orders_with_tick, load_working_stops(state, portfolio_id, splits, on=as_of)
            )
    sells = [o for o in orders_with_tick if o.side == "sell"]
    buys = [o for o in orders_with_tick if o.side == "buy"]

    placed = 0
    fills_count = 0
    any_failure = False
    # Simulated: broker outcomes are buffered and persisted together with the
    # portfolio snapshot in one transaction, so a crash can't leave fills
    # recorded without the snapshot that reflects them. External: see
    # ``place_external``.
    outcomes: list[tuple[Order, OrderStatus, Fill | None]] = [
        (order, "filled", fill) for order, fill in stop_fills
    ]
    if not dry_run:
        fills_count += len(stop_fills) + paper.fills
    #: ``status_reason`` per client id (simulated partial fills).
    reasons: dict[str, str] = {}
    #: Tickers whose send got no answer in this run, and those of them with
    #: another order that waits for the next run (REQ-LEAD-BRK-4).
    unanswered: set[str] = set()
    unknown_held: set[str] = set()

    #: The quotes the live safeguards read for this decision.
    live = risk_context.live if risk_context is not None else None
    live_quotes = live.quotes if live is not None else {}

    def place_external(order: Order) -> None:
        """Through :func:`~stonks.execution.send.send_one`: the row is
        committed as 'pending' *before* the broker sees the order, so no
        crash can leave a submitted order unrecorded. The next run's
        ``reconcile_orders`` looks every pending row up by client id and
        books it, or rejects it when the broker never received it. Fills
        are only ever booked from the broker's cumulative state, so never
        twice."""
        nonlocal placed, fills_count, any_failure
        result = send_one(
            state,
            sender,
            order,
            portfolio_id=portfolio_id,
            resend="ended",
            halts_on=as_of,
            on_claim=lambda: record_arrival_quote(
                state, order.client_id, live_quotes.get(order.ticker)
            ),
        )
        if result.outcome == "sent":
            placed += 1
            outcomes.append((order, "pending", None))
            fills_count += int(result.fill_inserted)
        elif result.outcome == "rejected":
            log.warning("tick.order.rejected", ticker=order.ticker, error=result.reason)
            outcomes.append((order, "rejected", None))
        elif result.outcome == "known":
            log.info("tick.order.skipped_already_submitted", client_id=order.client_id)
        else:
            # ``unknown``: it may have reached the broker, and nothing is
            # sent for it again until reconciliation settles it by client id
            # (19.8). ``busy`` or ``halted``: nothing was sent and the next
            # run decides afresh. Either way the run is not a clean one.
            any_failure = True
            if result.outcome == "unknown":
                unanswered.add(order.ticker)
            log.warning(
                "tick.order.failed",
                ticker=order.ticker,
                outcome=result.outcome,
                error=result.reason,
            )

    def place(batch: list[Order]) -> None:
        nonlocal placed, fills_count, any_failure
        for order in batch:
            if dry_run:
                placed += 1
                continue
            existing = _live_order_status(state, order.client_id)
            if existing is not None:
                log.info(
                    "tick.order.skipped_already_submitted",
                    client_id=order.client_id,
                    status=existing,
                )
                continue
            # orders already sent stay in the ledger and are synced next run
            run.check_time()
            if external:
                if order.ticker in unanswered:
                    # no row: the next run decides again once it is settled
                    log.warning("tick.order.held_by_unknown", client_id=order.client_id)
                    unknown_held.add(order.ticker)
                    continue
                place_external(order)
                continue
            if deferred:
                # P21: it stays working and fills at the next open
                placed += 1
                outcomes.append((order, "pending", None))
                continue
            try:
                fill = sender.place_order(order)
            except OrderRejectedError as exc:
                log.warning("tick.order.rejected", ticker=order.ticker, error=str(exc))
                outcomes.append((order, "rejected", None))
                continue
            except Exception as exc:
                any_failure = True
                log.warning("tick.order.failed", ticker=order.ticker, error=str(exc))
                continue
            placed += 1
            if fill is not None and fill.quantity < order.quantity - _QTY_EPSILON:
                # scaled down to cash (or volume): the row records what traded (TO-11)
                reasons[order.client_id] = (
                    f"filled {fill.quantity:g} of {order.quantity:g} requested"
                )
                order = replace(order, quantity=fill.quantity)
            outcomes.append((order, "filled" if fill else "rejected", fill))
            if fill is not None:
                fills_count += 1

    if dry_run and run.order_sink is not None:
        run.order_sink(
            BookDecision(
                portfolio_id=portfolio_id,
                orders=(*sells, *buys),
                adjustments=tuple(risk_adjustments),
                broker=broker if external else None,
                live=risk_context.live if risk_context is not None else None,
                portfolio=portfolio,
            )
        )

    # 19.8: a live book decides now and submits later (order tickets) when
    # it has an approve subscription, when submit_in_window is on, or when
    # a runaway run or halt holds its closes for a person.
    runaway = external and (
        runaway_reason(risk_adjustments) is not None or _runaway_halted(run, book)
    )
    ticket_summary: dict[str, int] | None = None
    # 19.16: a short sale of a hard to borrow name waits for a person, even
    # in auto. With tickets off, the rest of the book is still sent at once.
    hard_to_borrow: frozenset[str] = frozenset()
    if external and not dry_run and tickets_recorded(state):
        hard_to_borrow = hard_to_borrow_orders(
            sells,
            _live_borrow(book, broker),
            as_of,
            fee_rate=run.settings.live.hard_to_borrow_fee_rate,
        )
        if hard_to_borrow:
            log.info("tick.hard_to_borrow_held", client_ids=sorted(hard_to_borrow))
    run.check_time()
    if external and not dry_run and _writes_tickets(run, book, runaway):
        if buys:  # checked against the pre-sell cash, as at the broker
            second = apply_book_risk(buys, book_input, market, slice_policy)
            risk_adjustments.extend(second.adjustments)
            buys = second.orders
        ticket_summary = _write_book_tickets(
            run,
            book,
            broker,
            [*sells, *buys],
            risk_adjustments,
            runaway,
            hard_to_borrow,
            asset_classes=asset_classes,
        )
    else:
        if hard_to_borrow:
            waiting = [o for o in sells if o.client_id in hard_to_borrow]
            sells = [o for o in sells if o.client_id not in hard_to_borrow]
            ticket_summary = _write_book_tickets(
                run,
                book,
                broker,
                waiting,
                risk_adjustments,
                runaway,
                hard_to_borrow,
                asset_classes=asset_classes,
            )
        # Sells first. The first risk pass counted their expected proceeds,
        # so buys are re-checked against the portfolio as it stands after
        # the sells: a rejected or unfilled sell must not fund a buy. (An
        # external broker's portfolio object is not updated by fills, so its
        # buys are checked against the pre-sell cash: conservative.)
        place(sells)
        if buys and not dry_run and not deferred:
            second = apply_book_risk(buys, book_input, market, slice_policy)
            risk_adjustments.extend(second.adjustments)
            buys = second.orders
        place(buys)

    def hooks(after: Portfolio, marks: Mapping[str, float]) -> dict[str, Any]:
        return run_portfolio_hooks(
            PortfolioHookContext(
                state=state,
                tick_id=tick_id,
                as_of=as_of,
                portfolio_id=portfolio_id,
                portfolio=after,
                prices=marks,
                pipeline=pipeline,
                outcomes=outcomes,
                subscription_ids=book.subscription_ids,
                scoped=run.scoped,
                adjustments=tuple(risk_adjustments),
                owners=owners,
            ),
            log,
        )

    hook_summary: dict[str, Any] = {}
    stop_summary: dict[str, Any] = {}
    after = portfolio
    read_error: Exception | None = None
    if not dry_run and external:
        # Report what the broker made of each submission (e.g. rejected).
        booked = _order_statuses(state, [o.client_id for o, _, _ in outcomes])
        outcomes = [(o, booked.get(o.client_id, st), f) for o, st, f in outcomes]
        after, read_error = _account_after_orders(run, book, broker, account)
        if read_error is not None:
            _alert_account_unread(run, portfolio_id, placed)
        marks = dict(prices)
        unpriced = [t for t in held_tickers(after.positions) if t not in marks]
        if unpriced:
            marks.update(
                load_prices(
                    lake,
                    [],
                    unpriced,
                    as_of,
                    max_staleness_days=settings.max_price_staleness_days,
                ).prices
            )
        moving = [o.ticker for o, _, _ in outcomes] if read_error is not None else ()
        stop_summary = sync_stops(own_view(after), halt, unsure=(*moving, *unanswered))
        if book.spec.allow_short:
            # 19.13: the book's own shorts owe the broker's borrow fee since
            # the last accrual, booked so the P&L sees it the day it is owed
            financing = _live_financing(
                run, book, located, own_view(after), marks, since, asset_classes
            )
        book_marks = snapshot_marks(marks)
        with state.transaction():
            persist_corporate_actions()
            if financing is not None:
                record_accrual(state, portfolio_id, as_of, financing, tick_id=tick_id)
            _snapshot_portfolio(state, tick_id, after, book_marks, as_of, portfolio_id=scope)
            # attribution counts the book's own shares, never the owner's
            if connection:
                own_after = Portfolio(cash=after.cash, positions=own_view(after))
            elif manual_holdings or engine_holdings:
                own_after = strip_holdings(after, {**engine_holdings, **manual_holdings})[0]
            else:
                own_after = after
            hook_summary = hooks(own_after, marks)
    elif not dry_run:
        bars = stop_bars(portfolio.positions)
        with state.transaction():
            record_open_fills(state, paper, portfolio_id=scope)
            for order, order_status, fill in outcomes:
                _record_order(
                    state,
                    order,
                    status=order_status,
                    reason=reasons.get(order.client_id or ""),
                    portfolio_id=scope,
                )
                if order_status == "pending":
                    write_state(state, order.client_id, "accepted")
                if fill is not None:
                    _record_fill(
                        state, fill, portfolio_id=scope, arrival_price=_arrival(broker, fill)
                    )
            write_as_filled(state, stop_fills)
            persist_corporate_actions()
            if financing is not None:
                record_accrual(state, portfolio_id, as_of, financing, tick_id=tick_id)
            stop_summary = sync_stops(portfolio.positions, halt, bars)
            whole = merge_holdings(portfolio, manual_holdings) if manual_holdings else portfolio
            if engine_holdings:
                whole = merge_holdings(whole, engine_holdings)
            _snapshot_portfolio(state, tick_id, whole, prices, as_of, portfolio_id=scope)
            # attribution counts the book's own shares, never the owner's
            hook_summary = hooks(portfolio, prices)

    rejected = [order.ticker for order, st, _ in outcomes if st == "rejected"]
    if rejected:
        # Admins never see holdings: the operator alert counts, the owner
        # hears which tickers, and the log line keeps the detail.
        log.warning("tick.orders_rejected", tickers=rejected)
        _safe_notify(
            run.notifier,
            Notification(
                level="warning",
                title="orders rejected",
                message=f"{counted(len(rejected), 'order')} rejected by the broker",
                fields={"tick_id": tick_id, "as_of": as_of.isoformat(), "rejected": len(rejected)},
            ),
            log,
        )
        if not dry_run:
            _alert_owner(
                run,
                portfolio_id,
                category="order",
                title="Orders rejected",
                body=f"The broker rejected {counted(len(rejected), 'order')}: {name_some(rejected)}",
                # the run, so a second batch on one day still notifies
                key=f"rejected:{portfolio_id}:{tick_id}",
                # the runbook section, whose button opens this run's refused orders
                deep_link=f"/help/runbooks?tick={quote(str(tick_id), safe='')}#refused-order",
                urgency="high",
            )

    ended: list[str] = []
    if retired and run.scoped and not dry_run:
        holdings = (after if external else portfolio).positions
        ended = _end_retired_subscriptions(run, book, retired, retired_owned, holdings)
    exit_strategy_id = winner_id if pipeline.exit_only else None
    status: TickStatus = "ok" if not any_failure and read_error is None else "partial"
    done = result(
        status,
        None if exit_strategy_id else winner_id,
        placed,
        fills_count,
        {
            "winner_strategy_id": None if exit_strategy_id else winner_id,
            "winner_expected_return": pipeline.winner_return,
            **(
                {"reason": "no_candidates", "exit_strategy_id": exit_strategy_id}
                if exit_strategy_id
                else {}
            ),
            **not_scored,
            "stale_buys_dropped": pipeline.stale_buys,
            **_fallback_buys(pipeline.stale_buys, vendor),
            **_bar_sessions(book_prices),
            **({"fx_missing": pipeline.fx_missing} if pipeline.fx_missing else {}),
            **(pipeline.lots.summary() if pipeline.lots is not None else {}),
            **({"price_check_held": sorted(run.price_holds)} if run.price_holds else {}),
            **(
                {"data_stale": {k: list(v) for k, v in stale_strategies.items()}}
                if (
                    stale_strategies := {
                        k: v for k, v in run.data_stale.items() if k in strategy_ids
                    }
                )
                else {}
            ),
            **({"entry_price_unknown": no_entry} if no_entry else {}),
            **_not_trading_dropped(pipeline.stale_buys, not_trading),
            **({"outside_universe_skipped": outside} if outside else {}),
            **({"external_holdings_skipped": external_skipped} if external_skipped else {}),
            **({"retired_exits": sorted(o.ticker for o in exits)} if exits else {}),
            **({"retired_subscriptions_ended": ended} if ended else {}),
            **({"open_order_conflicts": open_conflicts} if open_conflicts else {}),
            **({"unknown_held": sorted(unknown_held)} if unknown_held else {}),
            **({"tickets": ticket_summary} if ticket_summary is not None else {}),
            **({"hard_to_borrow": sorted(hard_to_borrow)} if hard_to_borrow else {}),
            **halted(halt),
            **({"constructor": construction.method} if not book.legacy else {}),
            "orders_placed": placed,
            "fills": fills_count,
            "risk_adjustments": [a.as_dict() for a in risk_adjustments],
            **corporate_summary,
            **paper_summary,
            **({"financing": round(sum(e.amount for e in financing), 6)} if financing else {}),
            **stop_summary,
            **hook_summary,
            **({"account_read_failed": True} if read_error is not None else {}),
        },
    )
    return done if any_failure else replace(done, read_error=read_error)


#: Reads of the account after its orders went out, and the pause between them.
_ACCOUNT_READS = 3
_ACCOUNT_READ_WAIT_SECONDS = 2.0


def _account_after_orders(
    run: _TickRun, book: TickBook, broker: Broker, before: Portfolio
) -> tuple[Portfolio, Exception | None]:
    """The account once this run's orders are at the broker. A gateway that
    drops for a moment is asked again. One that stays away gives ``before``,
    the account as read when the run began, and the error: the orders are out
    and in the ledger, so the stops, the snapshot and the records of the day
    must not be lost with them."""
    error: Exception | None = None
    for attempt in range(_ACCOUNT_READS):
        if attempt:
            sleep(_ACCOUNT_READ_WAIT_SECONDS)
        run.check_time()
        try:
            return broker.fetch_portfolio(), None
        except TickTimeoutError:
            raise
        except Exception as exc:
            error = exc
            run.log.warning(
                "tick.account_unread",
                portfolio_id=book.portfolio_id,
                attempt=attempt + 1,
                error=str(exc),
                error_type=type(exc).__name__,
            )
    return before, error


def _alert_account_unread(run: _TickRun, portfolio_id: str, orders: int) -> None:
    then = f"{counted(orders, 'order')} went to the broker, and then the" if orders else "The"
    _alert_owner(
        run,
        portfolio_id,
        category="system",
        title="The broker stopped answering",
        body=(
            f"{then} account could not be read. Today's value is the one from the start of the"
            " run. The next run reads the account again."
        ),
        key=f"account_unread:{portfolio_id}:{run.tick_id}",
        urgency="high",
    )


# ---- live books: context, the reconciliation gate and tickets (19.8) ------------------


def _live_context(
    run: _TickRun,
    book: TickBook,
    broker: Broker | None,
    tickers: Sequence[str],
    external_positions: Mapping[str, float],
) -> LiveContext:
    """What the live safeguards see of ``book`` (never raises: a context
    that cannot be built is empty, and the rules then refuse to open)."""
    from stonks.production.live.context import build_live_context
    from stonks.production.rules._common import settings_of

    try:
        live = build_live_context(
            run.state,
            book.portfolio_id,
            run.as_of,
            broker=broker,
            tickers=tickers,
            lake=run.lake,
            account_settings=settings_of(book.spec.risk, "account_rules"),
            external_positions=external_positions,
            currency=book.spec.currency,
        )
    except Exception as exc:
        run.log.error("tick.live_context_failed", portfolio_id=book.portfolio_id, error=str(exc))
        return LiveContext(portfolio_id=book.portfolio_id)
    account = live.account
    if account is not None and account.account_type == "margin" and not run.dry_run:
        _check_margin(run, book, account)
    return live


def _live_financing(
    run: _TickRun,
    book: TickBook,
    source: BorrowSource | None,
    positions: Mapping[str, float],
    prices: Mapping[str, float],
    snapshot_since: date | None,
    asset_classes: Mapping[str, str],
) -> list[FinancingEvent] | None:
    """19.13: the borrow fees a short book at a real broker owes since its
    last accrual (else its last snapshot), at the broker's borrow rates.
    ``None`` when the broker has no borrow source or it fails: the clock
    then stays where it is and the next run charges the days."""
    if source is None:
        return None
    try:
        return live_short_financing(
            positions,
            prices,
            run.as_of,
            since=last_accrual(run.state, book.portfolio_id) or snapshot_since,
            borrow=source,
            asset_classes=asset_classes,
        )
    except Exception as exc:
        run.log.error("tick.live_financing_failed", portfolio_id=book.portfolio_id, error=str(exc))
        return None


def _check_margin(run: _TickRun, book: TickBook, account: LiveAccountState) -> None:
    """19.13: record a live margin account's cushion and alert when thin.
    The ``margin_call`` rule then reduces the book when it is too thin."""
    from stonks.production.live.margin import check_margin
    from stonks.production.rules._common import settings_of
    from stonks.production.rules.margin_call import MarginCallSettings

    settings = settings_of(book.spec.risk, "margin_call") or MarginCallSettings()
    try:
        check_margin(run.state, book.portfolio_id, account, settings, source="tick")
    except Exception as exc:  # a failed record never stops the book
        run.log.error("tick.margin_check_failed", portfolio_id=book.portfolio_id, error=str(exc))


def _tickers_of(state: SqliteState, client_ids: Sequence[str]) -> list[str]:
    """The tickers of these orders, sorted, each once."""
    marks = ", ".join("?" for _ in client_ids)
    rows = state.sql(
        f"SELECT DISTINCT ticker FROM orders WHERE client_id IN ({marks}) ORDER BY ticker",
        list(client_ids),
    )
    return [str(r["ticker"]) for r in rows]


def _unreconciled(run: _TickRun, book: TickBook, unresolved: Sequence[str]) -> BookResult:
    """The startup reconciliation gate is shut: orders of the book are still
    ``unknown`` at the broker, so the book decides nothing this run."""
    run.log.warning(
        "tick.orders_unreconciled", portfolio_id=book.portfolio_id, client_ids=list(unresolved)
    )
    # Admins never see holdings: the client ids name tickers, so only the
    # owner's alert (and the log line above) carries them.
    _safe_notify(
        run.notifier,
        Notification(
            level="warning",
            title="orders not reconciled",
            message=(
                f"{counted(len(unresolved), 'order')} in an unknown state at the broker;"
                " the book waits for reconciliation"
            ),
            fields={"tick_id": run.tick_id, "unknown_orders": len(unresolved)},
        ),
        run.log,
    )
    if not run.dry_run:
        _alert_owner(
            run,
            book.portfolio_id,
            category="order",
            title="Orders not reconciled",
            body=(
                f"{counted(len(unresolved), 'order')} in an unknown state at the broker, so the"
                " book waits for reconciliation: " + name_some(_tickers_of(run.state, unresolved))
            ),
            key=(
                f"unreconciled:{book.portfolio_id}:{run.as_of.isoformat()}:{batch_key(unresolved)}"
            ),
            deep_link="/help/runbooks#stuck-order",
            urgency="high",
        )
    return BookResult(
        portfolio_id=book.portfolio_id,
        status="noop",
        winner_strategy_id=None,
        orders_placed=0,
        fills=0,
        summary={"reason": "orders_unreconciled", "unknown_orders": list(unresolved)},
    )


def _approve_strategies(book: TickBook) -> set[str]:
    return {s for s, m in book.spec.strategy_modes.items() if m is Mode.APPROVE}


def _runaway_halted(run: _TickRun, book: TickBook) -> bool:
    """A ``runaway`` halt is in force for the book: whatever it lets through
    waits for a person."""
    return any(
        h.kind == "runaway"
        for h in active_halts(run.state, run.as_of, portfolio_id=book.portfolio_id)
    )


def _writes_tickets(run: _TickRun, book: TickBook, runaway: bool) -> bool:
    if not tickets_recorded(run.state):
        return False
    return run.settings.live.submit_in_window or runaway or bool(_approve_strategies(book))


def _write_book_tickets(
    run: _TickRun,
    book: TickBook,
    broker: Broker | None,
    orders: Sequence[Order],
    adjustments: Sequence[RiskAdjustment],
    runaway: bool,
    hard_to_borrow: Collection[str] = (),
    *,
    asset_classes: Mapping[str, str] | None = None,
) -> dict[str, int]:
    """One ticket per order (an order already in the ledger is left out),
    with the rules that touched it and the broker's what-if answer. The
    owner hears when tickets wait for them. Each ticket gets the window of
    its own calendar: coins after the 00:00 UTC close, stocks before the
    next open (REQ-LEAD-COIN-2, -3)."""
    state = run.state
    fresh = [o for o in orders if _live_order_status(state, o.client_id) is None]
    approve = _approve_strategies(book)
    auto = {s for s, m in book.spec.strategy_modes.items() if m is Mode.AUTO}
    rules = {o.client_id: [a.as_dict() for a in adjustments if a.ticker == o.ticker] for o in fresh}
    decided = datetime.now(UTC)
    written = write_tickets(
        state,
        fresh,
        portfolio_id=book.portfolio_id,
        tick_id=run.tick_id,
        as_of=run.as_of,
        window=order_windows(run.as_of, decided, run.settings.live.submit, asset_classes),
        hold=lambda o: ticket_hold(
            o,
            approve_strategies=approve,
            auto_strategies=auto,
            runaway=runaway,
            hard_to_borrow=o.client_id in hard_to_borrow,
        ),
        now=decided,
        rules=rules,
        previews=_what_if(broker, fresh, run.log),
    )
    waiting = [t.id for t in written if t.awaiting_approval]
    awaiting = len(waiting)
    run.log.info("tick.tickets_written", written=len(written), awaiting_approval=awaiting)
    if awaiting:
        _notify_awaiting(run, book.portfolio_id, waiting)
    return {
        "written": len(written),
        "awaiting_approval": awaiting,
        "approved": len(written) - awaiting,
    }


def _live_borrow(book: TickBook, broker: Broker | None) -> BorrowSource | None:
    """The borrow source a live book's short sales are checked against: the
    broker's own (``IbkrBroker.borrow``, today's locate), else the book's
    configured one (``borrow_check``, then ``squeeze_guard``)."""
    own = getattr(broker, "borrow", None)
    if isinstance(own, BorrowSource):
        return own
    return short_account(book.spec.risk)[1]


def _what_if(broker: Broker | None, orders: Sequence[Order], log: Any) -> dict[str, dict[str, Any]]:
    """The broker's what-if answer per order, when it can preview one. A
    failed preview is noted on the ticket, never fatal."""
    if broker is None or not isinstance(broker, MarginPreviewer):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for order in orders:
        try:
            preview = broker.what_if(order)
        except Exception as exc:
            log.warning("tick.what_if_failed", client_id=order.client_id, error=str(exc))
            out[order.client_id] = {"what_if_error": str(exc)[:200]}
            continue
        out[order.client_id] = {
            "what_if": {
                "commission": preview.commission,
                "commission_currency": preview.commission_currency,
                "initial_margin_change": preview.initial_margin_change,
                "maintenance_margin_change": preview.maintenance_margin_change,
                "equity_with_loan_after": preview.equity_with_loan_after,
                "warning": preview.warning,
            }
        }
    return out


def _alert_owner(
    run: _TickRun,
    portfolio_id: str,
    *,
    category: str,
    title: str,
    body: str,
    key: str,
    deep_link: str | None = None,
    urgency: Urgency | None = None,
) -> None:
    """The detailed version of an operator alert, for the portfolio's owner
    only (admins see counts, never holdings). A book without accounts (the
    legacy single book) has no owner to tell. Never raises. ``high``
    urgency (rejections, orders in an unknown state) bypasses quiet hours
    on a real-money portfolio only: the router publishes it as ``normal``
    for a paper one (REQ-NOTIF-TRADE-10)."""
    if not run.scoped:
        return
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    try:
        configured_router(run.state).publish(
            Event(
                category=category,  # type: ignore[arg-type]
                level="warning",
                urgency=urgency,
                title=title,
                body=body,
                audience=Audience.owner_of(portfolio_id),
                dedupe_key=key,
                deep_link=deep_link,
                portfolio_id=portfolio_id,
            )
        )
    except Exception as exc:
        run.log.error("tick.owner_alert_failed", portfolio_id=portfolio_id, error=str(exc))


def _data_halt(verdict: Any) -> bool:
    """Only missing or disputed prices hold the orders: no kill switch, no
    breaker and no stuck run is behind the halt."""
    return (
        bool(verdict.halts)
        and all(h["kind"] == "operational" for h in verdict.halts)
        and halted_by_data(verdict.reason)
    )


def _note_data_held(run: _TickRun, portfolio_id: str, tickers: Collection[str]) -> None:
    """Tell the portfolio's owner, and nobody else, that new orders of theirs
    waited for a price (REQ-DATA-INT-3). The data alert itself goes to the
    admins through the notifier. One note per run and set of tickers."""
    if run.dry_run or not tickers:
        return
    names = sorted(set(tickers))
    _alert_owner(
        run,
        portfolio_id,
        category="order",
        title="New buys are waiting for a good price",
        body=(
            f"Stonks has no price it trusts for {name_some(names)}, so nothing new was opened"
            " there. Sells still go out."
        ),
        key=f"data_held:{portfolio_id}:{run.as_of.isoformat()}:{batch_key(names)}",
        deep_link="/data",
    )


def _notify_awaiting(run: _TickRun, portfolio_id: str, ticket_ids: Sequence[str]) -> None:
    """A push to the owner: how many orders wait, and where, once per batch
    of tickets. No amounts or tickers leave the server. Normal urgency: only
    halts, rejections, drift and failures bypass quiet hours (owner decision
    NOTIF8)."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    rows = run.state.sql("SELECT name FROM portfolios WHERE id = ?", [portfolio_id])
    name = rows[0]["name"] if rows else portfolio_id
    count = len(ticket_ids)
    noun = "order waits" if count == 1 else "orders wait"
    try:
        configured_router(run.state).publish(
            Event(
                category="order",
                level="warning",
                urgency="normal",
                title="Orders wait for your approval",
                body=f"{count} {noun} for approval in {name}",
                audience=Audience.owner_of(portfolio_id),
                dedupe_key=f"tickets:{portfolio_id}:{batch_key(ticket_ids)}",
                deep_link=(
                    f"/orders/approvals?ticket={quote(ticket_ids[0], safe='')}"
                    if count == 1
                    else "/orders/approvals"
                ),
                portfolio_id=portfolio_id,
            )
        )
    except Exception as exc:
        run.log.error("tick.tickets_notify_failed", portfolio_id=portfolio_id, error=str(exc))


# ---- interrupted ticks ----------------------------------------------------------------

#: ``summary_json.error`` of a tick row closed by :func:`recover_interrupted_ticks`.
INTERRUPTED_ERROR = "interrupted: the process running the tick stopped before it finished"

#: ``summary_json`` key of a running tick: the host and process running it.
OWNER_KEY = "owner"
#: A running tick owned by another host is taken for dead after this long.
FOREIGN_TICK_MAX_AGE = timedelta(hours=12)
#: Ticks running in this process right now.
_RUNNING: set[str] = set()


def tick_owner() -> dict[str, Any]:
    """The host, process and process start of a tick (on its running row)."""
    owner: dict[str, Any] = {"host": socket.gethostname(), "pid": os.getpid()}
    start = this_owner().partition("@")[2]
    if start:
        owner["start"] = start
    return owner


def _owner_gone(tick_id: str, summary: str | None, started_at: str, now: datetime) -> bool:
    """A running row may be closed: it names no owner (written before
    owners were recorded), its owner process on this host is gone, or its
    owner is another host and the row is older than
    :data:`FOREIGN_TICK_MAX_AGE` (BE-44)."""
    try:
        owner = json.loads(summary).get(OWNER_KEY) if summary else None
    except (ValueError, AttributeError):
        owner = None
    if not isinstance(owner, dict):
        return True
    if owner.get("host") == socket.gethostname():
        pid = int(owner.get("pid") or 0)
        start = owner.get("start")
        spelled = f"{owner['host']}:{pid}" + (f"@{start}" if start else "")
        alive = bool(owner_alive(spelled)) if pid > 0 else False
        if alive and pid == os.getpid():  # this process: gone unless it runs it now
            return tick_id not in _RUNNING
        return not alive
    try:
        started = datetime.fromisoformat(started_at)
    except ValueError:
        return True
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return now - started > FOREIGN_TICK_MAX_AGE


def recover_interrupted_ticks(state: SqliteState, *, now: datetime | None = None) -> list[str]:
    """Close every ``tick_runs`` row still ``running`` whose process is gone
    as ``error`` (TO-06, BE-44).

    Call at the start of the process that runs ticks (the API, whose tick
    jobs never outlive it, or the ``local`` scheduler). A running row names
    the host and process that run it: a row of a live process (a CLI tick
    running right now) is left alone, and so is a young row of another
    host. A killed tick committed nothing past its last transaction, so a
    same-day rerun repeats it safely (idempotent client ids). Without this
    the stuck-tick health check fails for ever and the operational halt
    blocks every buy. Returns the closed ids."""
    clock = now or datetime.now(UTC)
    at = clock.isoformat(timespec="seconds")
    rows = state.sql(
        "SELECT id, started_at, summary_json FROM tick_runs WHERE status = 'running'"
        " ORDER BY started_at"
    )
    ids = [r["id"] for r in rows if _owner_gone(r["id"], r["summary_json"], r["started_at"], clock)]
    if not ids:
        return []
    summary = json.dumps({"error": INTERRUPTED_ERROR, "error_type": "Interrupted"})
    with state.transaction():
        for tick_id in ids:
            state.execute(
                "UPDATE tick_runs SET status = 'error', finished_at = ?, summary_json = ?"
                " WHERE id = ? AND status = 'running'",
                [at, summary, tick_id],
            )
    _log.warning("tick.recovered_interrupted", tick_ids=ids)
    return ids


# ---- plans from portfolios and subscriptions -----------------------------------------


def load_tick_plan(
    state: SqliteState,
    settings: TickSettings,
    traders: TraderFactory | None = None,
    *,
    dry_run: bool = False,
) -> TickPlan:
    """The books of every active portfolio (of an active owner), plus every
    enabled notify-mode subscription (design section 5, S6):

    - a simulated portfolio: one ``paper`` book over its paper subscriptions
      (auto ones are left out: the auto gate refuses them, this is the
      tick's own guard);
    - a portfolio that trades at a broker (``kind = broker``, or the default
      portfolio of an install whose ``[brokers].kind`` is external): an
      ``auto`` book over its running auto subscriptions, traded through its
      connection (``traders``), and a ``paper`` book over its paper
      subscriptions on its simulated paper account
      (:func:`~stonks.accounts.paper.ensure_paper_account`), so paper money
      never reaches the real account.

    The simulated default portfolio keeps a book while it holds positions,
    even with no strategy subscribed, so corporate actions on its holdings
    still apply. So does the paper book a regular investing plan bought
    into, a simulated portfolio or the paper account beside a portfolio at a
    broker: a fixed mix plan runs it alone, with no strategy ever subscribed
    (REQ-LEAD-PLAN-9). Every book is tightened by its owner's risk limits.

    At an external broker the system's paper ``pf_default`` rows stay paper
    (REQ-STRAT-GATE-18: only the owner turns a follow to approve or auto),
    and a live default that holds positions with no auto strategy is named
    in ``notices``. A dry run writes nothing (no paper account rows, no
    mode switch, BE-52)."""
    live_default = settings.broker_kind != "simulated"
    rows = state.sql(
        "SELECT p.*, u.risk_policy_json AS owner_risk_json FROM portfolios p"
        " JOIN users u ON u.id = p.owner_id WHERE p.status = 'active' AND u.status = 'active'"
        " AND p.paper_of IS NULL ORDER BY p.created_at, p.id"
    )
    subs = [
        Subscription.from_row(r)
        for r in state.sql(
            "SELECT s.* FROM subscriptions s JOIN users u ON u.id = s.user_id"
            " WHERE s.enabled = 1 AND u.status = 'active' ORDER BY s.created_at, s.id"
        )
    ]
    stopped = stopped_follows(state)
    plan_books = plan_portfolios(state)
    global_construction = settings.construction.as_mapping()
    books: list[TickBook] = []

    def add(
        portfolio: AccountPortfolio,
        own: list[Subscription],
        owner_risk: Mapping[str, Any],
        mode: Literal["paper", "auto"],
        *,
        keep_holdings: bool = False,
    ) -> None:
        spec = BookSpec.for_portfolio(
            portfolio,
            own,
            global_risk=settings.risk,
            global_construction=global_construction,
            default_initial_cash=settings.initial_cash,
            owner_risk=owner_risk or None,
            stopped=stopped,
        )
        on_paper = mode == "paper" and trades_at_broker(portfolio)
        held_on = paper_account_id(portfolio.id) if on_paper else portfolio.id
        if not spec.strategy_weights and not (keep_holdings and holds_positions(held_on)):
            return
        account: AccountPortfolio | None = portfolio
        parent: str | None = None
        if on_paper:
            paper = ensure_paper_account(state, portfolio, create=not dry_run)
            spec = replace(spec, portfolio_id=paper.id, broker="simulated")
            account, parent = paper, portfolio.id
        books.append(
            TickBook(
                spec=spec,
                owner_id=portfolio.owner_id,
                subscription_ids={
                    s.strategy_id: s.id
                    for s in own
                    if s.strategy_id in (spec.strategy_weights or {})
                },
                mode=mode,
                account=account,
                parent_id=parent,
                stopped={
                    s.strategy_id: stopped[s.id]
                    for s in own
                    if s.id in stopped and s.strategy_id in (spec.strategy_weights or {})
                },
            )
        )

    def trades_at_broker(portfolio: AccountPortfolio) -> bool:
        return portfolio.kind == "broker" or (live_default and portfolio.id == DEFAULT_PORTFOLIO_ID)

    def holds_positions(portfolio_id: str) -> bool:
        return bool(_load_or_seed_portfolio(state, 0.0, portfolio_id=portfolio_id).positions)

    for row in rows:
        portfolio = AccountPortfolio.from_row(row)
        owner_risk = json.loads(row["owner_risk_json"] or "{}")
        own = [s for s in subs if s.portfolio_id == portfolio.id]
        if trades_at_broker(portfolio):
            # approve and auto subscriptions share the broker account's book
            live = [s for s in own if s.mode.trades_live]
            # positions waiting for an answer need no run of their own: the
            # account opens when something runs on it or is to be sold
            if any(not s.auto_paused or stopped.get(s.id) == "exit" for s in live):
                add(portfolio, live, owner_risk, "auto")
        # The simulated default portfolio, and the paper book a plan bought
        # into, stay while they hold positions, so corporate actions apply
        # with no strategy subscribed.
        keep = portfolio.id in plan_books or (
            portfolio.id == DEFAULT_PORTFOLIO_ID and not trades_at_broker(portfolio)
        )
        paper = [s for s in own if s.mode is Mode.PAPER]
        add(portfolio, paper, owner_risk, "paper", keep_holdings=keep)
    notify = tuple(s for s in subs if s.mode is Mode.NOTIFY)
    notices: list[str] = []
    auto_default = any(b.portfolio_id == DEFAULT_PORTFOLIO_ID and b.mode == "auto" for b in books)
    if live_default and not auto_default and holds_positions(DEFAULT_PORTFOLIO_ID):
        notices.append(
            f"{DEFAULT_PORTFOLIO_ID} trades at {settings.broker_kind} and holds positions,"
            " but no auto subscription runs on it: nothing manages those holdings"
        )
    return TickPlan(books=tuple(books), notify=notify, traders=traders, notices=tuple(notices))


def _pause_on_broker_error(
    run: _TickRun, book: TickBook, outcome: BookResult, error: BaseException | str
) -> BookResult:
    """An auto book whose broker failed pauses its auto subscriptions. A
    short outage only skips the day (roadmap 19.5): a long one pauses
    through the broker health job and the reconciliation checks."""
    if book.mode != "auto" or run.dry_run or not run.scoped:
        return outcome
    if isinstance(error, TickTimeoutError):
        return outcome  # a slow day skips the book, it is no broker failure
    if is_short_outage(error):
        run.log.warning("tick.broker_outage", portfolio_id=book.portfolio_id, error=str(error))
        return replace(outcome, summary={**outcome.summary, "broker_outage": True})
    reason = broker_error_reason(error)
    try:
        paused = pause_auto(
            run.state,
            book.portfolio_id,
            book.subscriptions_in(Mode.AUTO) + book.subscriptions_in(Mode.APPROVE),
            reason,
            tick_id=run.tick_id,
            as_of=run.as_of,
        )
    except Exception as exc:  # pragma: no cover - best effort, the tick goes on
        run.log.error("tick.auto_pause_failed", portfolio_id=book.portfolio_id, error=str(exc))
        return outcome
    if not paused:
        return outcome
    return replace(outcome, summary={**outcome.summary, "auto_paused": paused})


def _main_owners(shares: Mapping[str, Mapping[str, float]], held: Sequence[str]) -> dict[str, str]:
    """The strategy with the largest share in each held ticker."""
    return {
        t: min(shares[t], key=lambda sid, s=shares[t]: (-abs(s[sid]), sid))
        for t in held
        if shares.get(t)
    }


def _retired_exit_orders(
    state: SqliteState,
    book: TickBook,
    retired_owned: dict[str, str],
    positions: Mapping[str, float],
    *,
    make_id: Callable[[str | None, str, SideToken], str],
    log: Any,
) -> list[Order]:
    """The closing orders for the retired strategies' own holdings (BE-18).
    REQ-STRAT-XA-2: the owner chooses; an open question or "keep" holds them."""
    exiting = _retired_exits(state, book, sorted(set(retired_owned.values())))
    exits = [
        Order(
            client_id=make_id(sid, t, "sell" if positions[t] > 0 else "cover"),
            ticker=t,
            side="sell" if positions[t] > 0 else "buy",
            quantity=abs(positions[t]),
            strategy_id=sid,
            position_effect="close",
        )
        for t, sid in sorted(retired_owned.items())
        if sid in exiting
    ]
    if exits:
        log.info("tick.retired_exits", tickers=sorted(o.ticker for o in exits))
    kept = sorted(t for t, sid in retired_owned.items() if sid not in exiting)
    if kept:
        log.info("tick.retired_held", tickers=kept)
    return exits


def _retired_exits(state: SqliteState, book: TickBook, retired: Sequence[str]) -> set[str]:
    """The retired strategies whose positions this book sells now: the
    owner answered "exit", or nobody was asked (BE-18). An open question or
    "keep" holds them (REQ-STRAT-XA-2)."""
    from stonks.accounts.retirement import choice_for_subscription

    out: set[str] = set()
    for sid in retired:
        if sid in book.stopped:
            if book.stopped[sid] == "exit":
                out.add(sid)
            continue
        sub_id = book.subscription_ids.get(sid)
        state_of = choice_for_subscription(state, sub_id) if sub_id else None
        if state_of in (None, "exit"):
            out.add(sid)
    return out


def _end_retired_subscriptions(
    run: _TickRun,
    book: TickBook,
    retired: Sequence[str],
    owned: Mapping[str, str],
    holdings: Mapping[str, float],
) -> list[str]:
    """Disable the book's subscriptions of retired strategies that hold
    nothing any more (BE-18; design: exit-only until flat, then disable).
    Audited as ``service:system``. Never raises."""
    from stonks.accounts.scope import Scope
    from stonks.accounts.subscriptions import SubscriptionRepository

    still = {sid for t, sid in owned.items() if abs(holdings.get(t, 0.0)) > _QTY_EPSILON}
    ended: list[str] = []
    repo = SubscriptionRepository(run.state)
    system = Scope.service("system")
    for sid in retired:
        sub_id = book.subscription_ids.get(sid)
        if sid in still or sub_id is None:
            continue
        try:
            repo.disable(system, sub_id, reason="strategy retired and its holdings are closed")
        except Exception as exc:  # pragma: no cover - best effort
            run.log.error("tick.retired_disable_failed", subscription_id=sub_id, error=str(exc))
            continue
        ended.append(sub_id)
    return ended


def _pause_inactive_auto(run: _TickRun, book: TickBook, outcome: BookResult) -> BookResult:
    """Pause the book's auto subscriptions whose strategy is not active
    (BE-01): the book already left them out, this makes it stick."""
    if book.mode != "auto" or run.dry_run or not run.scoped:
        return outcome
    by_strategy: dict[str, list[str]] = {}
    for sid in inactive_auto(book, run.active):
        if sid in book.subscription_ids:
            by_strategy.setdefault(sid, []).append(book.subscription_ids[sid])
    if not by_strategy:
        return outcome
    paused: list[str] = []
    for sid, ids in by_strategy.items():
        status = run.statuses.get(sid, "missing")
        try:
            paused += pause_auto(
                run.state,
                book.portfolio_id,
                ids,
                strategy_not_active_reason(status),
                tick_id=run.tick_id,
                as_of=run.as_of,
            )
        except Exception as exc:  # pragma: no cover - best effort, the tick goes on
            run.log.error("tick.auto_pause_failed", portfolio_id=book.portfolio_id, error=str(exc))
    if not paused:
        return outcome
    prior = list(outcome.summary.get("auto_paused") or [])
    return replace(outcome, summary={**outcome.summary, "auto_paused": [*prior, *paused]})


def applied_limits(spec: BookSpec) -> dict[str, Any]:
    """The risk limits a book run applied (REQ-PORT-RULE-21, P41): the
    book's merged policy and each strategy slice's tighter one, so a past
    decision shows the limits in force then. ``None`` means no limit."""
    return {
        "policy": spec.risk.model_dump(mode="json"),
        "strategies": {
            sid: policy.model_dump(mode="json")
            for sid, policy in sorted(spec.risk_overrides.items())
        },
    }


def _record_portfolio_run(
    run: _TickRun, book: TickBook, outcome: BookResult, started_at: str
) -> None:
    """One ``portfolio_runs`` row per book. Never raises."""
    state = run.state
    if run.dry_run or not run.scoped:
        return
    try:
        if not runs_recorded(state):
            return
        halted = outcome.summary.get("halted") or {}
        breached = any(
            h.kind in _BREACH_KINDS and h.scope == "portfolio"
            for h in active_halts(state, run.as_of, portfolio_id=book.portfolio_id)
        )
        rejected = state.sql(
            "SELECT COUNT(*) FROM orders WHERE tick_id = ? AND portfolio_id = ?"
            " AND status = 'rejected'",
            [run.tick_id, book.portfolio_id],
        )[0][0]
        status = "paused" if outcome.summary.get("auto_paused") else outcome.status
        error = outcome.summary.get("error")
        record_run(
            state,
            PortfolioRun(
                tick_id=run.tick_id,
                portfolio_id=book.portfolio_id,
                as_of=run.as_of,
                mode=book.run_mode,
                status=status,
                started_at=started_at,
                finished_at=_iso_now(),
                orders_placed=outcome.orders_placed,
                fills=outcome.fills,
                orders_rejected=int(rejected),
                risk_breached=breached,
                halted=halted.get("halt"),
                error=f"{outcome.summary.get('error_type', 'Error')}: {error}" if error else None,
                paper_subscriptions=book.subscriptions_in(Mode.PAPER),
                auto_subscriptions=sorted(
                    book.subscriptions_in(Mode.AUTO) + book.subscriptions_in(Mode.APPROVE)
                ),
                construction=_book_construction(run, book),
            ),
        )
    except Exception as exc:
        run.log.error("tick.portfolio_run_failed", portfolio_id=book.portfolio_id, error=str(exc))


def _book_construction(run: _TickRun, book: TickBook) -> dict[str, Any] | None:
    """The book's constructor and every knob value this run (REQ-PORT-CON-16),
    or ``None`` when its construction does not validate."""
    try:
        construction = (
            run.settings.construction
            if book.legacy
            else ConstructionSettings.from_mapping(book.spec.construction)
        )
    except Exception:
        return None
    return construction.as_mapping()


def _notify_signals(run: _TickRun) -> list[NotifySignal]:
    if not run.plan.notify:
        return []
    signals = run.all_signals() if _needs_shadow_signals(run) else run.signals
    out: list[NotifySignal] = []
    for sub in run.plan.notify:
        # a strategy scored today with no picks still counts: that is the
        # day its exits are written (BE-16)
        if sub.strategy_id not in signals.scores:
            continue
        scores = signals.scores[sub.strategy_id]
        picks = sorted(scores.items(), key=lambda p: p[1], reverse=True)
        out.append(
            NotifySignal(
                subscription_id=sub.id,
                user_id=sub.user_id,
                strategy_id=sub.strategy_id,
                portfolio_id=sub.portfolio_id,
                picks=tuple(picks),
                ranks_names=getattr(signals.instances.get(sub.strategy_id), "ranks_names", False)
                is True,
            )
        )
    return out


# ---- helpers ---------------------------------------------------------------


def _reduces(order: Order) -> bool:
    """A sell of a long or a cover of a short (never a short sale)."""
    if order.position_effect is not None:
        return order.position_effect == "close"
    return order.side == "sell"


def _client_id_fn(as_of: date, portfolio_id: str) -> Callable[[str | None, str, SideToken], str]:
    """Deterministic client ids (:func:`make_client_id`: the default
    portfolio keeps the pre-accounts format, others carry their id)."""

    def make(strategy_id: str | None, ticker: str, side: SideToken) -> str:
        return make_client_id(
            as_of=as_of,
            strategy_id=strategy_id or PORTFOLIO_STRATEGY,
            ticker=ticker,
            side=side,
            portfolio_id=portfolio_id,
        )

    return make


#: The gate name decisions and logs carry for REQ-DATA-LOSS-7.
DATA_STALE_GATE = "data_stale"


def _data_stale(
    lake: DuckDBLake, registry: StrategyRegistry, settings: TickSettings, as_of: date
) -> dict[str, tuple[DataKind, ...]]:
    """REQ-DATA-LOSS-7: each strategy that reads index membership,
    fundamentals or calendars past their set age, with the stale kinds. A
    read that fails holds nothing and is logged."""
    if not settings.data_age.enabled:
        return {}
    try:
        index = settings.universe_id is not None and settings.universe_id in index_universe_ids(
            lake
        )
        reads = {
            h.id: kinds_for_strategy(h.class_path, h.params, index_universe=index)
            for h in registry.list_all()
            if h.status != "retired"
        }
        reads = {sid: kinds for sid, kinds in reads.items() if kinds}
        if not reads:
            return {}
        now = datetime.combine(as_of + timedelta(days=1), time(), UTC)
        stale = stale_kinds(last_updates(lake), now, settings.data_age)
    except Exception as exc:
        _log.warning("tick.data_age_unreadable", error=str(exc))
        return {}
    held: dict[str, tuple[DataKind, ...]] = {
        sid: tuple(k for k in kinds if k in stale)
        for sid, kinds in reads.items()
        if any(k in stale for k in kinds)
    }
    if held:
        _log.warning("tick.data_stale", strategies={k: list(v) for k, v in held.items()})
    return held


def _price_holds(state: SqliteState, as_of: date) -> frozenset[str]:
    """Roadmap 23.6: the tickers the day's price check held. A read that
    fails holds nothing and is logged (the stale-price guard still runs)."""
    from stonks.production.price_check import price_holds

    try:
        held = price_holds(state, as_of)
    except Exception as exc:
        _log.warning("tick.price_holds_unreadable", error=str(exc))
        return frozenset()
    if held:
        _log.warning("tick.price_check_holds", tickers=sorted(held))
    return held


def _not_trading_dropped(
    dropped: Sequence[str], not_trading: Mapping[str, NotTrading]
) -> dict[str, Any]:
    """The buys left out because the name no longer trades, for the summary."""
    gone = sorted(set(dropped) & set(not_trading))
    return {"not_trading_dropped": gone} if gone else {}


#: ``summary.decision`` of a book (or a tick) that had nothing to trade.
NOTHING_TO_TRADE = "nothing to trade"
#: ``summary.decision`` of a book (or a tick) that decided nothing because
#: its strategies could not be scored. Never read as a calm day.
NOT_SCORED = "not scored, so nothing was sold"


def _hold_unscored(
    run: _TickRun,
    book: TickBook,
    unscored: Mapping[str, ScoreFailure],
    held: Sequence[str],
    log: Any,
) -> dict[str, Any]:
    """Say what a book holds because it could not be scored: the book's
    summary, a log line and the owner's alert. Nothing when all was scored."""
    failed = sorted(sid for sid, failure in unscored.items() if failure.whole)
    if not failed and not held:
        return {}
    log.warning("tick.not_scored", strategies=failed, held=list(held))
    if held and not run.dry_run:
        count = counted(len(held), "position")
        _alert_owner(
            run,
            book.portfolio_id,
            category="risk",
            title="Positions held",
            body=(
                f"Stonks could not score {count} today, so it did not sell "
                f"{'it' if len(held) == 1 else 'them'}: {name_some(held)}. "
                "Check the strategy, or sell by hand if you want to."
            ),
            key=f"not_scored:{book.portfolio_id}:{run.as_of.isoformat()}",
            urgency="high",
        )
    return {"not_scored": {"strategies": failed, "held": list(held)}}


def _alert_unscored(run: _TickRun) -> None:
    """Tell the operators which strategies could not be scored today. The
    raw errors stay in the log and no holding is named. Never raises."""
    signals = run.signals if run._shadow is None else run.signals.merged(run._shadow)
    failed = sorted(sid for sid, failure in signals.unscored.items() if failure.whole)
    if not failed or run.dry_run:
        return
    _safe_notify(
        run.notifier,
        Notification(
            level="warning",
            title="strategies not scored",
            message=(
                f"{counted(len(failed), 'strategy')} could not be scored, so the "
                f"positions they own are held: {name_some(failed)}"
            ),
            fields={
                "tick_id": run.tick_id,
                "as_of": run.as_of.isoformat(),
                "strategies": len(failed),
            },
        ),
        run.log,
    )


def _bar_sessions(book: PriceBook) -> dict[str, Any]:
    """REQ-DATA-ING-13: the session date of the bar each price came from,
    as ``{"bar_sessions": {date: [tickers]}}`` (empty when no price)."""
    by_day: dict[str, list[str]] = {}
    for ticker, day in sorted(book.bar_dates.items()):
        by_day.setdefault(day.isoformat(), []).append(ticker)
    return {"bar_sessions": by_day} if by_day else {}


def _fallback_buys(dropped: Sequence[str], vendor: VendorWatch | None) -> dict[str, Any]:
    """The dropped buys whose newest price came from a source real money
    does not open on (REQ-DATA-LOSS-2). Nothing when there are none."""
    names = [t for t in dropped if vendor is not None and t in vendor.other_source]
    return {"fallback_buys_dropped": names} if names else {}


def _buyable(book: PriceBook, due: Mapping[str, date] | None) -> frozenset[str]:
    """Fresh tickers, less those whose due session bar is missing."""
    if not due:
        return book.fresh
    return frozenset(
        t for t in book.fresh if t not in due or book.bar_dates.get(t, date.min) >= due[t]
    )


def _in_universe(scores: Mapping[str, float], universe: Sequence[str] | None) -> dict[str, float]:
    if universe is None:
        return dict(scores)
    allowed = set(universe)
    return {t: r for t, r in scores.items() if t in allowed}


def _build_broker(
    portfolio: Portfolio,
    settings: TickSettings,
    prices: dict[str, float],
    as_of: date,
    factory: BrokerFactory | None = None,
    volumes: dict[str, float] | None = None,
    asset_classes: dict[str, str] | None = None,
) -> Broker:
    """The one place the tick constructs its broker around ``portfolio``.

    A simulated broker fills at the latest close through
    ``settings.simulated_costs`` and gets what that cost model reads, as in
    backtests: each ticker's asset class and the volume of the priced bar."""
    if factory is not None:
        broker = factory(portfolio)
    else:
        broker = settings.simulated_costs.build_broker(portfolio)
    if isinstance(broker, SimulatedBroker):
        broker.set_asset_classes(asset_classes or {})  # type: ignore[arg-type]
        broker.set_prices(prices, as_of=as_of, volumes=volumes)
    return broker


def _halt_hold(
    state: SqliteState, as_of: date, book: TickBook
) -> Callable[[Order], str | None] | None:
    """What a halt in force holds back of a paper book's working orders:
    every order under ``all``, orders that do not reduce a position under
    ``buys``. ``None`` when nothing is halted. The legacy book carries no
    owner id: its owner comes from the portfolio row, as the gate reads it
    (TO-02)."""
    from stonks.production.hooks.risk_halts import portfolio_owner

    owner = book.owner_id
    if owner is None and halts_enabled(state):
        owner = portfolio_owner(state, book.portfolio_id)
    halts = active_halts(state, as_of, portfolio_id=book.portfolio_id, user_id=owner)
    if book.parent_id is not None:
        halts += active_halts(state, as_of, portfolio_id=book.parent_id)
    modes = {h.halt for h in halts}
    if not modes:
        return None
    mode = "all" if "all" in modes else "buys"

    def hold(order: Order) -> str | None:
        if mode == "all" or not _reduces(order):
            return f"cancelled by a halt ({mode})"
        return None

    return hold


def _paper_broker(portfolio: Portfolio, settings: TickSettings, book: TickBook) -> SimulatedBroker:
    """The broker a paper book's working orders fill through at the next
    open: the backtest's fill model and cost model, on margin for a short
    book."""
    broker = settings.simulated_costs.build_broker(
        portfolio, fill_model=settings.execution.fill_model()
    )
    if book.spec.allow_short:
        broker.enable_shorts(*short_account(book.spec.risk))
    return broker


def _shadow_phase(run: _TickRun) -> dict[str, Any]:
    """Advance the model books; return the tick-summary fragment. Never
    raises: a model-book failure must not fail the real tick."""
    settings, lake, state, log = run.settings, run.lake, run.state, run.log
    if run.dry_run or not settings.shadow_enabled:
        return {}

    def checkout(strategy_id: str) -> Strategy:
        run.check_time()  # past the phase's limit the remaining books wait a day
        return run.pool.checkout(strategy_id)

    try:
        shadow = run.shadow_signals()
        statuses: tuple[str, ...] = ("shadow",)
        if settings.model_books == "all":
            shadow = run.signals.merged(shadow)
            statuses = ("active", "shadow")
        # Shadow portfolios may hold tickers outside the universe too.
        version_books = active_version_books(state, run.registry)
        shadow_held = sorted(
            {*shadow_held_tickers(state), *version_held_tickers(state, version_books)}
        )
        stores = [shadow_book(h.id) for s in statuses for h in run.registry.list_all(status=s)]
        stores += [b.store for b in version_books]
        waiting = {w.order.ticker for b in stores for w in b.working(state)}
        shadow_actions = load_corporate_actions(lake, [*shadow_held, *waiting])
        book = load_prices(
            lake,
            settings.names(),
            shadow_held,
            run.as_of,
            max_staleness_days=settings.max_price_staleness_days,
        )
        shadow_prices = book.prices
        base_context = None
        if needs_risk_context(settings.risk):
            base_context = build_risk_context(
                lake,
                state,
                Portfolio(cash=0.0),
                shadow_prices,
                run.as_of,
                policy=settings.risk,
                universe=[*settings.names(), *shadow_held],
                cost_model=settings.costs,
                volumes=book.volumes,
            )
        outcomes = evaluate_shadow_strategies(
            state,
            run.registry,
            shadow.ranked(),
            book.prices,
            _asset_classes(lake, [*settings.names(), *shadow_held]),
            run.as_of,
            run.tick_id,
            settings,
            buyable=run.buyable(book),
            volumes=book.volumes,
            corporate_actions=shadow_actions,
            strategies=checkout,
            statuses=statuses,
            risk_context=base_context,
            lake=lake,
            unscored=shadow.unscored,
        )
    except Exception as exc:
        log.error("tick.shadow_failed", error=str(exc), error_type=type(exc).__name__)
        return {"shadow_error": f"{type(exc).__name__}: {exc}"}
    summary: dict[str, Any] = {"shadow": [o.as_dict() for o in outcomes]}
    if version_books:
        summary.update(
            _version_book_phase(run, version_books, book, shadow_held, shadow_actions, base_context)
        )
    return summary


def _version_book_phase(
    run: _TickRun,
    books: Sequence[VersionBook],
    book: Any,
    held: Sequence[str],
    actions: Any,
    base_context: Any,
) -> dict[str, Any]:
    """Advance the model version books (roadmap 22.6): each candidate model
    and the live one it competes with. Never raises."""
    settings, state = run.settings, run.state
    try:
        loaders = {b.store.book_id: b.load for b in books}
        own = settings.own_lists or {}
        version_lists = {b.store.book_id: own[b.strategy_id] for b in books if b.strategy_id in own}
        signals = Ranker(
            registry=run.registry,
            lake=run.lake,
            universe=settings.universe,
            threshold=settings.threshold,
            universe_id=settings.universe_id,
            loaders=loaders,
            costs=settings.costs,
            check=run.check_time,
            session=run.pit_session(),
            own=version_lists,
        ).score(as_of=run.as_of)

        def strategy(bid: str) -> Strategy:
            run.check_time()
            found = signals.instances.get(bid)
            return found if found is not None else loaders[bid]()

        outcomes = evaluate_books(
            state,
            [b.store for b in books],
            signals.ranked(),
            book.prices,
            _asset_classes(run.lake, [*settings.names(), *held]),
            run.as_of,
            run.tick_id,
            settings,
            strategies=strategy,
            buyable=run.buyable(book),
            volumes=book.volumes,
            corporate_actions=actions,
            risk_context=base_context,
            lake=run.lake,
            unscored=signals.unscored,
        )
    except Exception as exc:
        run.log.error("tick.version_books_failed", error=str(exc), error_type=type(exc).__name__)
        return {"model_versions_error": f"{type(exc).__name__}: {exc}"}
    summary: dict[str, Any] = {"model_versions": [o.as_dict() for o in outcomes]}
    # 23.9: each classifier version's forecasts, for its live calibration.
    try:
        calibration = track_calibration(
            state,
            run.lake,
            [(b.strategy_id, b.version, strategy(b.store.book_id)) for b in books],
            [*settings.names(), *held],
            run.as_of,
        )
    except Exception as exc:  # a model that fails to load must not fail the tick
        run.log.error("tick.calibration_failed", error=str(exc), error_type=type(exc).__name__)
        calibration = []
    if calibration:
        summary["model_calibration"] = calibration
    return summary


def _record_signal_phase(run: _TickRun) -> None:
    """Store the day's signals and events (``production.signals``) of every
    strategy scored this tick, after the model books advanced. Never
    raises: a failure here must not fail the tick."""
    if run.dry_run:
        return
    try:
        if not signals_recorded(run.state):
            return
        scored = run.signals if run._shadow is None else run.signals.merged(run._shadow)
        record_signals(
            run.state,
            run.lake,
            scored.scores,
            scored.instances,
            unscored=scored.unscored,
            tick_id=run.tick_id,
            as_of=run.as_of,
            max_price_staleness_days=run.settings.max_price_staleness_days,
        )
    except Exception as exc:
        run.log.error("tick.signals_failed", error=str(exc), error_type=type(exc).__name__)


def _safe_notify(notifier: Notifier | None, notification: Notification, log: Any) -> None:
    """Notifiers promise never to raise; guard anyway so a misbehaving one
    can never fail or mask the outcome of a tick."""
    if notifier is None:
        return
    try:
        notifier.notify(notification)
    except Exception as exc:
        log.error("tick.notify_failed", error=str(exc), error_type=type(exc).__name__)


def _with_fx(
    run: _TickRun, market: MarketView, currency: str, tickers: Sequence[str]
) -> MarketView:
    """``market`` with each ticker's currency and the FX rates known at the
    tick's ``as_of`` (REQ-PORT-CON-19, P12). Only when some ticker is in
    another currency; a lake that cannot be read leaves no rates, so opening
    orders in another currency are dropped rather than sized at par."""
    from stonks.fx.units import instrument_currencies

    target = currency.upper()
    try:
        currencies = instrument_currencies(run.lake, tickers)
        foreign = {c for c in currencies.values() if c != target}
        if not foreign:
            return market
        rates = load_fx_rates(run.lake, {*foreign, target}, end=run.as_of)
    except Exception as exc:
        run.log.warning("tick.fx_unreadable", currency=target, error=str(exc))
        currencies, rates = dict.fromkeys(tickers, "unknown"), FxRates([])
    return replace(market, currencies=currencies, fx=rates)


def _book_marks(run: _TickRun, currency: str, marks: Mapping[str, float]) -> dict[str, float]:
    """``marks`` in ``currency`` at the rates known at ``as_of`` (PNL-18).
    A ticker with no rate keeps its own price, and the log names it."""
    from stonks.fx.book import book_fx

    market = _with_fx(run, MarketView(as_of=run.as_of, prices=marks), currency, list(marks))
    fx = book_fx(market.currencies, marks, currency, market.fx, run.as_of)
    if fx is None:
        return dict(marks)
    if fx.missing:
        run.log.warning("tick.snapshot_fx_missing", currency=fx.currency, missing=dict(fx.missing))
    return fx.convert_prices(marks)


def _asset_classes(lake: DuckDBLake, tickers: Sequence[str]) -> dict[str, str]:
    unique = sorted(set(tickers))
    return lake.get_asset_classes(unique) if unique else {}


def utc_today(clock: Callable[[], datetime] | None = None) -> date:
    """Today's date in UTC, the calendar all stored timestamps use.
    ``clock`` returns an aware datetime (default: the system clock)."""
    return (clock() if clock is not None else datetime.now(UTC)).astimezone(UTC).date()


def _new_tick_id(as_of: date) -> str:
    return f"tick_{as_of.isoformat()}_{uuid.uuid4().hex[:8]}"


def _iso_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _ledger_scoped(state: SqliteState) -> bool:
    """The ledger tables carry ``portfolio_id`` (accounts schema, 010)."""
    cols = {r["name"] for r in state.sql("SELECT name FROM pragma_table_info('orders')")}
    return "portfolio_id" in cols


def _scoped(portfolio_id: str | None, sql: str, params: list[Any]) -> tuple[str, list[Any]]:
    """``sql`` (ending in a WHERE clause or none) narrowed to one portfolio."""
    if portfolio_id is None:
        return sql, params
    joiner = " AND " if " WHERE " in sql else " WHERE "
    return f"{sql}{joiner}portfolio_id = ?", [*params, portfolio_id]


def _refuse_backdated(
    state: SqliteState, as_of: date, log: Any, portfolio_ids: Sequence[str]
) -> None:
    """Refuse when any traded portfolio's own ledger (tick snapshots; a
    broker sync's rows are not the tick's) is already past ``as_of``."""
    for portfolio_id in portfolio_ids:
        latest = _latest_snapshot_as_of(state, portfolio_id=portfolio_id)
        if latest is not None and as_of < latest:
            log.error(
                "tick.backdated_refused",
                latest_snapshot_as_of=latest.isoformat(),
                portfolio_id=portfolio_id,
            )
            raise BackdatedTickError(
                f"refusing to trade as_of {as_of.isoformat()}: the portfolio already has a "
                f"snapshot for {latest.isoformat()}; run with --dry-run to inspect a past date"
            )


def _latest_snapshot_as_of(state: SqliteState, portfolio_id: str | None = None) -> date | None:
    """``as_of`` of the portfolio's latest dated tick snapshot (``None``: none)."""
    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id, tick_only=True)
    latest = state.sql(
        f"SELECT MAX(as_of) AS as_of FROM portfolio_snapshots WHERE {where}", params
    )[0]["as_of"]
    return date.fromisoformat(latest) if latest else None


def _load_or_seed_portfolio(
    state: SqliteState, initial_cash: float, portfolio_id: str | None = None
) -> Portfolio:
    # NULL as_of (rows written without one) sorts last under DESC.
    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id, tick_only=True)
    rows = state.sql(
        f"SELECT cash, positions_json FROM portfolio_snapshots WHERE {where}"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        params,
    )
    if not rows:
        return Portfolio(cash=initial_cash, positions={})
    row = rows[0]
    return Portfolio(cash=float(row["cash"]), positions=json.loads(row["positions_json"]))


def _working_orders(state: SqliteState, portfolio_id: str | None) -> dict[str, str]:
    """Orders still working at the broker, of this portfolio only, so a
    split adjusts each portfolio's orders exactly once."""
    working = working_orders(state)
    if portfolio_id is None or not working:
        return working
    marks = ",".join("?" for _ in working)
    rows = state.sql(
        f"SELECT client_id FROM orders WHERE portfolio_id = ? AND client_id IN ({marks})",
        [portfolio_id, *working],
    )
    mine = {r["client_id"] for r in rows}
    return {cid: t for cid, t in working.items() if cid in mine}


def _position_owner(
    state: SqliteState,
    registry: StrategyRegistry,
    held: Sequence[str],
    log: Any,
    portfolio_id: str | None = None,
    candidates: set[str] | None = None,
) -> str | None:
    """The active strategy behind the most recent fill on a held ticker of
    this portfolio, or None when every strategy that bought the holdings is
    no longer active (or, for a subscription book, no longer in it)."""
    placeholders = ",".join("?" for _ in held)
    sql, params = _scoped(
        portfolio_id,
        "SELECT strategy_id FROM orders"
        " WHERE status IN ('filled', 'partially_filled') AND strategy_id IS NOT NULL"
        f" AND ticker IN ({placeholders})",
        list(held),
    )
    rows = state.sql(f"{sql} ORDER BY updated_at DESC, created_at DESC, rowid DESC", params)
    allowed = {h.id for h in registry.list_all(status="active")}
    if candidates is not None:
        shadow = {h.id for h in registry.list_all(status="shadow")}
        allowed = (allowed | shadow) & candidates
    for row in rows:
        if row["strategy_id"] in allowed:
            return row["strategy_id"]
    log.warning(
        "tick.exit.no_active_owner",
        held=list(held),
        owners=sorted({r["strategy_id"] for r in rows}),
    )
    return None


def _drop_open_order_conflicts(
    state: SqliteState, orders: list[Order], log: Any, portfolio_id: str | None = None
) -> tuple[list[Order], list[dict[str, str]]]:
    """Drop orders on a (ticker, side) that already has a working order at
    the broker under another client_id (e.g. yesterday's GTC buy still
    open): the portfolio doesn't show it yet, so deciding again would double
    the position once both fill."""
    placeholders = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    # a protective stop is not a competing order: an exit joins its OCA
    # group instead (19.10)
    protective = " AND protective = 0" if stops_recorded(state) else ""
    sql, params = _scoped(
        portfolio_id,
        f"SELECT client_id, ticker, side FROM orders WHERE status IN ({placeholders}){protective}",
        list(NON_TERMINAL_STATUSES),
    )
    open_rows = state.sql(sql, params)
    kept: list[Order] = []
    conflicts: list[dict[str, str]] = []
    for order in orders:
        clash = [
            r["client_id"]
            for r in open_rows
            if r["ticker"] == order.ticker
            and r["side"] == order.side
            and r["client_id"] != order.client_id
        ]
        if clash:
            log.warning(
                "tick.order.open_order_conflict",
                ticker=order.ticker,
                side=order.side,
                open_client_ids=clash,
            )
            conflicts.append({"ticker": order.ticker, "side": order.side})
            continue
        kept.append(order)
    return kept, conflicts


_ORDER_STATUSES: frozenset[str] = frozenset(get_args(OrderStatus))


def _order_statuses(state: SqliteState, client_ids: Sequence[str | None]) -> dict[str, OrderStatus]:
    """Booked status per client id. Only known ``OrderStatus`` values are
    returned, so the caller falls back to the submission's own status."""
    ids = [c for c in client_ids if c]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = state.sql(
        f"SELECT client_id, status FROM orders WHERE client_id IN ({placeholders})", ids
    )
    return {r["client_id"]: r["status"] for r in rows if r["status"] in _ORDER_STATUSES}


def _live_order_status(state: SqliteState, client_id: str | None) -> str | None:
    """Status of an order already in the ledger that must not be placed
    again (anything but rejected/cancelled), or None when it may be placed."""
    rows = state.sql(
        "SELECT status FROM orders WHERE client_id = ? AND status NOT IN ('rejected', 'cancelled')",
        [client_id],
    )
    return rows[0]["status"] if rows else None


def _record_order(
    state: SqliteState,
    order: Order,
    status: OrderStatus,
    reason: str | None = None,
    portfolio_id: str | None = None,
) -> None:
    # ON CONFLICT DO UPDATE lets a retried tick progress the status of a
    # previously-``rejected`` order to ``filled`` if the re-submission
    # succeeds (clearing the old rejection reason). The WHERE guard avoids
    # rewriting ``updated_at`` when nothing changed (a retried tick
    # replaying an already-filled order). ``portfolio_id`` is written only
    # on insert (it is immutable).
    # The decision columns (BL-32) are written on insert only: a retried
    # order keeps the decision it was first placed with.
    now = _iso_now()
    extra: dict[str, Any] = {}
    if portfolio_id is not None:
        extra["portfolio_id"] = portfolio_id
    if tca_recorded(state):
        extra.update(decision_values(order))
    if order.position_effect is not None and "position_effect" in ledger_columns(state, "orders"):
        extra["position_effect"] = order.position_effect  # migration 021
    extra.update(order_live_values(order, ledger_columns(state, "orders")))  # migration 028
    has_state = "state" in ledger_columns(state, "orders")
    if has_state:
        # 19.8: the tick writes the fine state with the status (every
        # status is also a state). A re-record (a rerun resubmitting a
        # rejected order) starts the order's life again from that state.
        extra["state"] = status
    reset = ",\n            state = excluded.state" if has_state else ""
    if "sent_at" in ledger_columns(state, "orders"):
        # Sent again after it ended: it is for the session after this send,
        # not the one of its first (``session_over``).
        extra["sent_at"] = now
        reset += (
            ",\n            sent_at = CASE WHEN orders.status IN ('rejected', 'cancelled')"
            " THEN excluded.sent_at ELSE orders.sent_at END"
        )
    extra_col = "".join(f", {c}" for c in extra)
    extra_val = ", ?" * len(extra)
    state.execute(
        f"""
        INSERT INTO orders
            (client_id, tick_id, strategy_id, ticker, side, quantity,
             order_type, limit_price, status, status_reason, broker_order_id,
             created_at, updated_at{extra_col})
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?{extra_val})
        ON CONFLICT (client_id) DO UPDATE SET
            status = excluded.status,
            status_reason = excluded.status_reason,
            updated_at = excluded.updated_at{reset}
          WHERE orders.status IS NOT excluded.status
             OR orders.status_reason IS NOT excluded.status_reason
        """,
        [
            order.client_id,
            order.tick_id,
            order.strategy_id,
            order.ticker,
            order.side,
            order.quantity,
            order.order_type,
            order.limit_price,
            status,
            reason,
            now,
            now,
            *extra.values(),
        ],
    )


def _arrival(broker: Broker, fill: Fill) -> float | None:
    """The pre-cost price a simulated fill was priced from (the close it
    filled at): its arrival price for TCA. Unknown for other brokers."""
    reference = getattr(broker, "reference_price", None)
    if not callable(reference):
        return None
    value = reference(fill.order_client_id)
    return float(value) if isinstance(value, int | float) else None


def _record_fill(
    state: SqliteState,
    fill: Fill,
    portfolio_id: str | None = None,
    arrival_price: float | None = None,
) -> None:
    extra: dict[str, Any] = {}
    if portfolio_id is not None:
        extra["portfolio_id"] = portfolio_id
    if arrival_price is not None and tca_recorded(state):
        extra["arrival_price"] = arrival_price
    extra.update(fill_live_values(fill, ledger_columns(state, "fills")))  # migration 028
    extra_col = "".join(f", {c}" for c in extra)
    extra_val = ", ?" * len(extra)
    state.execute(
        f"""
        INSERT INTO fills
            (order_client_id, ticker, quantity, price, fee, filled_at{extra_col})
        VALUES (?, ?, ?, ?, ?, ?{extra_val})
        """,
        [
            fill.order_client_id,
            fill.ticker,
            fill.quantity,
            fill.price,
            fill.fee,
            utc_iso(fill.filled_at),
            *extra.values(),
        ],
    )


def _snapshot_portfolio(
    state: SqliteState,
    tick_id: str | None,
    portfolio: Portfolio,
    prices: dict[str, float],
    as_of: date,
    portfolio_id: str | None = None,
) -> None:
    total = portfolio.total_value(prices)
    extra_col, extra_val = (", portfolio_id", ", ?") if portfolio_id is not None else ("", "")
    state.execute(
        f"""
        INSERT INTO portfolio_snapshots
            (tick_id, as_of, taken_at, cash, positions_json, total_value{extra_col})
        VALUES (?, ?, ?, ?, ?, ?{extra_val})
        """,
        [
            tick_id,
            as_of.isoformat(),
            _iso_now(),
            portfolio.cash,
            json.dumps(portfolio.positions, sort_keys=True),
            total,
            *([portfolio_id] if portfolio_id is not None else []),
        ],
    )


def _close_tick(state: SqliteState, tick_id: str, status: TickStatus, summary: dict) -> None:
    # The tick_runs CHECK constraint accepts 'running' | 'ok' | 'partial' | 'error'.
    # 'noop' is a TickResult-only distinction (no candidates were ranked); persist
    # it as 'ok' and leave the "it was a no-op" signal in summary_json.
    db_status: _DBTickStatus = "ok" if status == "noop" else status
    state.execute(
        "UPDATE tick_runs SET finished_at=?, status=?, summary_json=? WHERE id=?",
        [_iso_now(), db_status, json.dumps(summary, sort_keys=True), tick_id],
    )
