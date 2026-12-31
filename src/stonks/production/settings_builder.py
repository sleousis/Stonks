"""The one place that turns ``Settings`` into what a production tick runs
with, so every entrypoint (``stonks tick``, the REST API, ...) trades under
the same risk policy, shadow switch, alert routing and broker."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from stonks.accounts.models import Portfolio as AccountPortfolio
from stonks.config import Settings
from stonks.config_overrides.fingerprint import settings_fingerprint
from stonks.core.protocols import Broker
from stonks.core.types import Portfolio
from stonks.engine.book_checks import engine_sleeves
from stonks.execution.brokers import SimulatedCosts, broker_mode, make_broker
from stonks.lab.parallel import default_max_workers
from stonks.notify import Notifier, notifier_from_settings
from stonks.production.own_lists import OwnList
from stonks.production.portfolio_broker import linked_trader, open_portfolio_broker
from stonks.production.tick import (
    BrokerFactory,
    TickPlan,
    TickSettings,
    TraderFactory,
    load_tick_plan,
)
from stonks.store.state import SqliteState


@dataclass(frozen=True)
class TickRuntime:
    settings: TickSettings
    notifier: Notifier
    #: None for the default simulated broker (the tick builds it itself).
    broker_factory: BrokerFactory | None = None
    #: ``[production].books_from_subscriptions``.
    books_from_subscriptions: bool = True
    #: The lake a broker reads a stored FX rate from.
    lake_path: str | Path | None = None

    def plan_for(self, state: SqliteState, *, dry_run: bool = False) -> TickPlan | None:
        """The books to trade: one per portfolio from its subscriptions when
        ``books_from_subscriptions`` is on, else ``None`` (the tick's
        default single book over every active strategy). A dry run's plan
        writes nothing."""
        if not self.books_from_subscriptions:
            return None
        return load_tick_plan(
            state,
            self.settings,
            traders=connection_traders(state, self.lake_path),
            dry_run=dry_run,
        )


def connection_traders(state: SqliteState, lake_path: str | Path | None = None) -> TraderFactory:
    """Auto books trade through their portfolio's connection, opened inside
    the tick (:func:`~stonks.production.portfolio_broker.linked_trader`), so
    a broken connection fails (and pauses) only its own book. ``lake_path``:
    where a trader finds a stored FX rate when its broker quotes none."""

    def open_trader(account: AccountPortfolio) -> Broker:
        return linked_trader(state, account, lake_path=lake_path)

    return open_trader


def submit_broker_opener(
    settings: Settings, state: SqliteState, traders: TraderFactory | None = None
) -> Callable[[str], Broker]:
    """The broker each portfolio's tickets go to (the ``live_submit`` job,
    roadmap 19.8), by the one rule of
    :func:`~stonks.production.portfolio_broker.open_portfolio_broker`. A
    portfolio that trades at no broker has no tickets to send and is
    refused."""

    def open_broker(portfolio_id: str) -> Broker:
        broker = open_portfolio_broker(settings, state, portfolio_id, trader=traders)
        if broker is None:
            raise ValueError(f"portfolio {portfolio_id!r} does not trade at a broker")
        return broker

    return open_broker


def build_tick_settings(
    settings: Settings,
    universe: Sequence[str],
    *,
    scoped: bool = False,
    bars_due: Mapping[str, date] | None = None,
    own_lists: Mapping[str, OwnList] | None = None,
) -> TickSettings:
    """Simulated fill costs follow ``SimulatedCosts.from_settings``:
    ``[backtest.costs]`` when configured (legacy ``[production]``
    ``slippage_bps`` / ``fee_per_trade`` then ignored), else the legacy pair.
    ``scoped``: the universe was narrowed by the caller (explicit tickers),
    so holdings outside it are left alone (``TickSettings.scoped``).
    ``bars_due``: a scheduled tick's due session bars (``TickSettings.bars_due``).
    ``own_lists``: the strategies that choose from a stored universe of their
    own (``TickSettings.own_lists``)."""
    p = settings.production
    costs = SimulatedCosts.from_settings(settings)
    return TickSettings(
        universe=list(universe),
        threshold=p.threshold,
        initial_cash=p.initial_cash,
        slippage_bps=costs.slippage_bps,
        fee_per_trade=costs.fee_per_trade,
        costs=costs.model,
        max_price_staleness_days=p.max_price_staleness_days,
        signal_timeout_seconds=p.signal_timeout_seconds,
        book_timeout_seconds=p.book_timeout_seconds,
        risk=p.risk,
        shadow_enabled=p.shadow_enabled,
        broker_kind=settings.brokers.kind,
        broker_mode=broker_mode(settings),
        dividend_withholding_rate=p.dividend_withholding_rate,
        construction=p.construction,
        model_books=p.model_books,
        quit_rule=p.quit_rule,
        risk_monitor=p.risk_monitor,
        decay=p.decay,
        feature_drift=p.feature_drift,
        stale_candidate_days=settings.lifecycle.stale_candidate_days,
        data_age=p.data_age,
        decisions=p.decisions,
        scoped=scoped,
        bars_due=dict(bars_due) if bars_due else None,
        fetched_daily=p.universe,
        scoring_workers=p.scoring_workers or default_max_workers(),
        parallel_min_estimates=p.parallel_min_estimates,
        universe_id=p.universe if isinstance(p.universe, str) and not scoped else None,
        live=p.live,
        paper_fills=p.paper_fills,
        paper_controls=p.paper_controls,
        execution=settings.backtest.execution,
        lots=settings.backtest.lots,
        engine_sleeves=engine_sleeves(settings.engine),
        budget_seconds=p.tick_budget_minutes * 60.0,
        benchmark=settings.lab.benchmark,
        ranked_universe=p.universe if scoped else (),
        settings_hash=settings_fingerprint(settings),
        own_lists=own_lists,
    )


def build_tick_runtime(
    settings: Settings,
    universe: Sequence[str],
    *,
    scoped: bool = False,
    bars_due: Mapping[str, date] | None = None,
    own_lists: Mapping[str, OwnList] | None = None,
) -> TickRuntime:
    """The simulated default gets no factory (the tick builds its in-memory
    broker, no keys needed). ``alpaca`` is strictly opt-in via
    ``[brokers].kind``; its factory connects lazily, inside the tick, so a
    missing key fails that tick (recorded as ``error``), nothing else."""
    factory: BrokerFactory | None = None
    if settings.brokers.kind != "simulated":

        def connect(portfolio: Portfolio) -> Broker:
            return make_broker(settings, portfolio)

        factory = connect

    return TickRuntime(
        settings=build_tick_settings(
            settings, universe, scoped=scoped, bars_due=bars_due, own_lists=own_lists
        ),
        notifier=notifier_from_settings(settings),
        broker_factory=factory,
        books_from_subscriptions=settings.production.books_from_subscriptions,
        lake_path=settings.lake.path,
    )
