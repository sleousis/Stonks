"""The engine process: the always-on intraday loop (roadmap 21.2.5).

:class:`EngineProcess` wires the parts of 21.2 into one loop for the
intraday books:

```
live:   StreamRunner (reconnects, bars, backfill) --every event--> EngineProcess.on_event
replay: a finite StreamingSource (a recording, lake bars) -------> EngineProcess.on_event

EngineProcess.on_event -> EventDriver -> bar close -> EngineProcess.on_bar_close:
    1. skip a close the crashed run already handled (the checkpoint)
    2. write the decision bars to the bar store (live), so the step sees them
    3. per book: IntradayRouter.on_bar_close (simulated fills, reconcile)
    4. the step learns the new fills from the ledger
    5. marks: intraday P&L (IntradayPnlTracker, 21.3.3), each book's marked
       value, then trip_intraday_loss and the halts in force (event_verdict);
       a stop-all kill switch cancels the book's working orders (21.3.2)
    6. DecisionStep: signals, build_orders with RiskContext.intraday (the
       intraday rules), session gates, flatten orders
    7. per book: trip_intraday_runaway, gate_event_orders, then
       IntradayRouter.route(orders); each sent order feeds the monitor's
       event to order histogram (21.3.4)
    8. checkpoint and heartbeat in engine_runs
```

The :class:`~stonks.engine.monitor.EngineMonitor` (21.3.4) is attached to
the driver, so it measures every dispatch and publishes the
``engine_status`` row the API, ``/metrics`` and the dead-man read.

- **Startup** (:meth:`EngineProcess.start`) runs before the first order.
  A run left ``running`` is marked ``crashed``. A simulated book is
  rebuilt from the ledger (starting cash plus fills), and its orders that
  died with the old process are ended. Then every router runs the startup
  reconciliation and ``require_reconciled``: an order still ``unknown``
  stops the start. Nothing is sent before this passes.
- **Restart without re-sending.** Client ids are deterministic and the
  router never sends one already in the ledger. A replay that resumes after
  a crash also skips every close up to the crashed run's checkpoint.
- **Flatten.** A book with ``flatten_at_close`` gets closing orders from
  the step in the flatten window, sent through the router like any other
  order. When the step fails on a bar, the flatten orders are still built
  and sent.
- **Stop.** A stop request in the control directory, :meth:`stop`, the end
  of a finite source or the ``stop_at`` time (the close plus a margin) ends
  the loop, and the run row keeps who asked and why. Every book is then
  reconciled one last time and its working orders end: all of them after
  the close, what ``[engine] on_stop_orders`` says before it
  (:mod:`stonks.engine.session_end`).

:func:`build_engine` builds a process from ``[engine]``. The entry point is
``python -m stonks.engine run|replay``.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol, cast

from stonks.accounts.coins import coin_costs, coin_settings
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.corporate_actions import CorporateActions
from stonks.core.entries import PositionEntry
from stonks.core.interval import Interval
from stonks.core.protocols import Broker, Strategy
from stonks.core.stream import StreamBar, StreamEvent
from stonks.core.types import Order, Portfolio
from stonks.engine.control import EngineControl
from stonks.engine.crash_guard import CrashLimit, check_crash_limit
from stonks.engine.driver import BarClose, EventDriver
from stonks.engine.history import ENGINE_ACTOR, EngineHistory
from stonks.engine.monitor import EngineMonitor
from stonks.engine.price_collar import PriceCollar, band_is_on
from stonks.engine.recovery import (
    EngineMode,
    EngineRun,
    EngineRuns,
    end_lost_orders,
    ledger_fills,
    ledger_portfolio,
)
from stonks.engine.router import ROUTER_PRIORITY, IntradayRouter, RouteAck
from stonks.engine.session_end import (
    EngineOrder,
    end_working_orders,
    explain_ended,
    open_engine_orders,
)
from stonks.engine.sessions import (
    FLATTEN_STRATEGY_ID,
    NO_HALTS,
    HaltTable,
    SessionRulebook,
    flatten_orders,
)
from stonks.engine.settings import StopOrdersPolicy, strategy_base
from stonks.engine.sim_broker import IntradaySimBroker, SessionKey, calendar_session_key
from stonks.engine.step import DecisionStep, StepBook, StepDecision
from stonks.execution.reconcile import reconcile_orders
from stonks.lab.dataset import listed_tickers
from stonks.logging import get_logger
from stonks.production.corporate_actions import load_corporate_actions
from stonks.production.ownership import managed_view, owned_positions, traded_tickers
from stonks.store.state import SqliteState
from stonks.streaming.bars import BarBuilder
from stonks.streaming.base import StreamingSource

if TYPE_CHECKING:
    from stonks.backtest.costs import CostModel
    from stonks.backtest.fills import MinuteFillSettings
    from stonks.config import Settings
    from stonks.engine.halt_feed import HaltFeed
    from stonks.engine.order_words import RejectedOrder
    from stonks.engine.status import EngineStatusStore
    from stonks.production.intraday_halts import EventVerdict
    from stonks.production.intraday_pnl import IntradayPnlTracker
    from stonks.production.rules._intraday import IntradayContext
    from stonks.store.bars import BarStore

_log = get_logger("stonks.engine.process")

#: How often an idle engine writes its heartbeat.
HEARTBEAT_EVERY = timedelta(seconds=30)


@dataclass
class EngineBook:
    """One intraday book. ``broker=None`` makes a simulated book, built at
    start from ``initial_cash`` and the ledger's fills."""

    spec: StepBook
    broker: Broker | None = None
    initial_cash: float = 100_000.0
    fill: MinuteFillSettings | None = None
    cost_model: CostModel | None = None
    session_key: SessionKey | None = calendar_session_key

    def __post_init__(self) -> None:
        if not self.spec.portfolio_id:
            raise ValueError(f"engine book {self.spec.id!r} needs a portfolio_id")

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def portfolio_id(self) -> str:
        return str(self.spec.portfolio_id)

    @property
    def simulated(self) -> bool:
        return self.broker is None or isinstance(self.broker, IntradaySimBroker)


@dataclass(frozen=True)
class RoutedDecision:
    """One book's decision on one bar close and what the router did."""

    decision: StepDecision
    acks: tuple[RouteAck, ...]

    @property
    def orders(self) -> list[Order]:
        return self.decision.orders


@dataclass
class StartReport:
    run_id: str
    crashed: list[EngineRun] = field(default_factory=list)
    #: The crashed run this start resumes, and the close it resumes after.
    recovered_from: str | None = None
    resume_after: datetime | None = None
    lost_orders: dict[str, list[str]] = field(default_factory=dict)
    #: Orders of an earlier session ended at this start, per broker book.
    swept_orders: dict[str, list[str]] = field(default_factory=dict)
    reconciled: dict[str, int] = field(default_factory=dict)


@dataclass
class EngineStats:
    events: int = 0
    bar_closes: int = 0
    skipped_closes: int = 0
    decisions: int = 0
    orders_routed: int = 0
    orders_sent: int = 0
    orders_known: int = 0
    orders_rejected: int = 0
    orders_held: int = 0
    flatten_orders: int = 0
    step_errors: int = 0
    #: Closes with no decision, because their bars did not reach the lake.
    closes_held: int = 0
    route_errors: int = 0
    #: Orders the halts in force stopped at the event (21.3.2).
    orders_halted: int = 0
    #: Opening orders held back because their ticker misses minutes of the
    #: session (REQ-LEAD-LIVE-10).
    orders_gap_held: int = 0
    #: Halts the engine opened: intraday loss and order bursts.
    halts_tripped: int = 0
    #: Working orders a stop-all kill switch cancelled.
    orders_cancelled: int = 0
    #: Working orders ended by the end of the session or the stop.
    orders_ended: int = 0
    last_close_at: datetime | None = None

    def snapshot(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out["last_close_at"] = self.last_close_at.isoformat() if self.last_close_at else None
        return out


class LiveRunner(Protocol):
    """What the engine needs of a live stream: the
    :class:`~stonks.streaming.runner.StreamRunner` of its own process, or the
    app's one stream (:class:`~stonks.streaming.feed.EngineFeed`)."""

    source: StreamingSource
    subscribers: list[Callable[[StreamEvent], object]]

    def run(self) -> object: ...

    def stop(self) -> None: ...


class EngineProcess:
    """See the module doc. Give either ``source`` (a replay) or ``runner``
    (live). ``on_decision`` sees every routed decision (tests, the console)."""

    name = "engine"

    def __init__(
        self,
        *,
        strategies: Mapping[str, Strategy],
        books: Sequence[EngineBook],
        lake: Any,
        state: SqliteState,
        universe: Sequence[str],
        session: date,
        source: StreamingSource | None = None,
        runner: LiveRunner | None = None,
        clock: Clock = SYSTEM_CLOCK,
        interval: Interval = Interval.MIN_1,
        control: EngineControl | None = None,
        stop_at: datetime | None = None,
        threshold: float = 0.0,
        halts: HaltTable = NO_HALTS,
        stale_after: timedelta | None = None,
        bar_store: BarStore | None = None,
        on_decision: Callable[[RoutedDecision], object] | None = None,
        settle: timedelta | None = None,
        status: EngineStatusStore | None = None,
        engine_id: str = "default",
        calendar: str = "XNYS",
        publish_seconds: float = 15.0,
        pnl: IntradayPnlTracker | None = None,
        notify_halts: bool = True,
        accept_delayed: bool = False,
        delayed_lag: timedelta = timedelta(minutes=15),
        halt_feed: HaltFeed | None = None,
        crash_limit: CrashLimit | None = None,
        decision_budget: float | None = 5.0,
        perf: Callable[[], float] = time.perf_counter,
        session_window: tuple[datetime, datetime] | None = None,
        on_stop_orders: StopOrdersPolicy = "cancel_openings",
        usual_volume: Callable[[str, datetime], float | None] | None = None,
        marked: Callable[[], Collection[str]] | None = None,
        expected_costs: CostModel | None = None,
        listed: Sequence[str] | None = None,
    ) -> None:
        if (source is None) == (runner is None):
            raise ValueError("give the engine either a source (replay) or a runner (live)")
        if not books:
            raise ValueError("the engine needs at least one book")
        self.mode: EngineMode = "replay" if source is not None else "live"
        self.books = list(books)
        self.lake = lake
        self.state = state
        self.universe = list(dict.fromkeys(universe))
        self.session = session
        self.clock = clock
        self.interval = interval
        self.control = control
        self.stop_at = stop_at
        #: The session's open and close. Past the close no day order can
        #: work, and one decided before the open belongs to an earlier session.
        self.session_window = session_window
        self.on_stop_orders: StopOrdersPolicy = on_stop_orders
        #: Usual full-market minute volumes for the simulated fills (LIVE-11).
        self._usual_volume = usual_volume
        #: The backtest's cost model: each order keeps what it expects, to
        #: compare with what the fills cost (INTRA-4).
        self._expected_costs = expected_costs
        #: The tickers that miss minutes of the session: nothing opens on
        #: them (LIVE-10). The live runner knows them.
        self._marked: Callable[[], Collection[str]] = marked or getattr(
            runner, "marked_tickers", frozenset[str]
        )
        self.halts = halts
        #: Exchange halts from the broker (ADV8). ``None``: the stale-data
        #: gate is the only guard.
        self.halt_feed = halt_feed
        self.bar_store = bar_store
        self.stats = EngineStats()
        self.runs = EngineRuns(state, clock=clock)
        #: The engine history (REQ-ADV-IMON-12).
        self.history = EngineHistory(state, clock=clock)
        #: Crashes that stop every further start (REQ-ADV-PROC-9).
        self.crash_limit = crash_limit if crash_limit is not None else CrashLimit()
        self._perf = perf
        #: Who asked for the stop (a person, a job, the CLI).
        self._stop_actor: str | None = None
        #: Halts already in the history, so each is written once.
        self._halts_recorded: set[int] = set()
        self.run_id: str | None = None
        self.resume_after: datetime | None = None
        self._source = source
        self._runner = runner
        #: Hear every routed decision (the session log, tests).
        self.decision_subscribers: list[Callable[[RoutedDecision], object]] = (
            [on_decision] if on_decision is not None else []
        )
        self._stop = threading.Event()
        self._stop_reason: str | None = None
        #: Who asked for the stop (a person, a job, the engine itself).
        self._stop_actor: str | None = None
        self._brokers: dict[str, Broker] = {}
        self._routers: dict[str, IntradayRouter] = {}
        self._last_fill: dict[str, int] = {b.id: 0 for b in self.books}
        #: Per book, what its positions cost and the fills, marks and
        #: positions that was read for.
        self._entries: dict[str, tuple[Any, dict[str, PositionEntry]]] = {}
        #: The splits the books' ledgers are read with, loaded at the start.
        self._splits: CorporateActions | None = None
        #: The strategy behind each routed client id (the ledger keeps only
        #: registered strategy ids).
        self._owner: dict[str, str | None] = {}
        self._registered: frozenset[str] = frozenset()
        self._last_heartbeat: datetime | None = None
        #: Intraday risk state per book (21.3.2): the session's marked
        #: values, when each order went out, the halts in force now.
        self._equity: dict[str, list[tuple[datetime, float]]] = {b.id: [] for b in self.books}
        self._sent: dict[str, list[datetime]] = {b.id: [] for b in self.books}
        self._intraday: dict[str, IntradayContext] = {}
        self._verdicts: dict[str, EventVerdict] = {}
        self._notify_halts = notify_halts
        self.pnl = pnl
        stream = source if source is not None else runner.source  # type: ignore[union-attr]
        # delayed quotes build bars only when ``[streaming]
        # accept_delayed_quotes`` allows it, and those bars are marked
        builder = BarBuilder(
            interval=interval, accept_delayed=accept_delayed, coverage=stream.volume_coverage
        )
        self.driver = EventDriver(stream, clock=clock, builder=builder, settle=settle)
        self.monitor = EngineMonitor(
            self.driver,
            engine_id=engine_id,
            calendar=calendar,
            health=getattr(runner, "health", None),
            store=status,
            publish_seconds=publish_seconds,
            delayed_data=accept_delayed,
            decision_budget=decision_budget,
            books=[
                {
                    "id": b.id,
                    "portfolio_id": b.portfolio_id,
                    "simulated": b.simulated,
                    "tickers": sorted(b.spec.tickers) if b.spec.tickers is not None else None,
                }
                for b in self.books
            ],
        )
        self.monitor.attach()
        self.step = DecisionStep(
            strategies,
            [b.spec for b in self.books],
            lake,
            universe=self.universe,
            portfolio=self._priced_portfolio,
            interval=interval,
            threshold=threshold,
            halts=halts,
            stale_after=stale_after,
            delayed_lag=delayed_lag,
            fresh_reads=self.mode == "live",
            intraday=lambda book_id, _at: self._intraday.get(book_id),
            listed=listed,
        )
        #: The names a strategy that ranks sees (the replay reads the same).
        self.listed = list(self.universe if listed is None else listed)
        self.driver.register(self, name=self.name, priority=ROUTER_PRIORITY)

    # ---- lifecycle --------------------------------------------------------------------

    @property
    def started(self) -> bool:
        return self.run_id is not None

    @property
    def stop_reason(self) -> str | None:
        return self._stop_reason

    def broker(self, book_id: str) -> Broker:
        return self._brokers[book_id]

    def router(self, book_id: str) -> IntradayRouter:
        return self._routers[book_id]

    def book_portfolio(self, book_id: str) -> Portfolio:
        """What ``book_id`` holds. A simulated broker holds the book alone.
        A real broker account can hold the owner's own shares and other
        books' too, so the book sees only what its own fills bought
        (``production.ownership.managed_view``), in the session's shares: it
        never decides on, exits or flattens a holding that is not its own."""
        account = self._brokers[book_id].fetch_portfolio()
        book = next(b for b in self.books if b.id == book_id)
        if not book.simulated:
            owned = owned_positions(self.state, book.portfolio_id, self._splits, on=self.session)
            account, _ = managed_view(account, owned)
        sleeve = book.spec.tickers
        if sleeve is None:
            return account
        # a portfolio shared with the daily trading run (ADV10): the book
        # sees only the positions of its own tickers
        positions = {t: q for t, q in account.positions.items() if t in sleeve}
        return Portfolio(cash=account.cash, positions=positions)

    def _priced_portfolio(self, book_id: str) -> Portfolio:
        """:meth:`book_portfolio` with what each position cost, from the
        ledger, for the strategies' stops (REQ-FLOW-BLOCK-18). A restart
        reads the same. Prices are in the unit of the marks (the lake's):
        a simulated book fills in it, a real broker in the major unit."""
        portfolio = self.book_portfolio(book_id)
        marked = self.step.last_bar_at
        days = {t: marked[t].date() for t, q in portfolio.positions.items() if q and t in marked}
        longs = frozenset(t for t, q in portfolio.positions.items() if q > 0)
        key = (self._last_fill[book_id], days, longs, frozenset(portfolio.positions))
        cached = self._entries.get(book_id)
        if cached is None or cached[0] != key:
            from stonks.production.entries import book_entries, ledger_entry_fills

            book = next(b for b in self.books if b.id == book_id)
            entries = book_entries(
                self.step.lake,
                ledger_entry_fills(self.state, book.portfolio_id),
                portfolio.positions,
                self.session,
                bar_dates=days,
                actions=self._splits,
            )
            cached = self._entries[book_id] = (
                key,
                {
                    t: replace(e, unit=1.0) if book.simulated else e.converted(1.0 / e.unit)
                    for t, e in entries.items()
                },
            )
        portfolio.entries = cached[1]
        return portfolio

    def start(self) -> StartReport:
        """Recover, reconcile, then open the routers. Raises
        ``ReconciliationPendingError`` while an order stays ``unknown``."""
        crashed = self.runs.mark_crashed()
        for run in crashed:
            self.history.record(
                "crash",
                actor=ENGINE_ACTOR,
                reason="the run was still marked running at the next start: its process ended"
                " without stopping",
                run_id=run.id,
                details={"last_close_at": run.last_close_at, "heartbeat_at": run.heartbeat_at},
            )
        # three crashes in ten minutes: no start, halts, admins alerted
        check_crash_limit(
            self.state,
            [b.portfolio_id for b in self.books],
            now=self.clock.now(),
            limit=self.crash_limit,
            mode=self.mode,
            notify=self._notify_halts,
        )
        recovered = next(
            (
                r
                for r in reversed(crashed)
                if r.session_date == self.session and r.mode == self.mode
            ),
            None,
        )
        if recovered is not None:
            resume = self.runs.checkpoint_for(self.session, self.mode)
            self.resume_after = resume.last_close_at if resume is not None else None
        report = StartReport(
            run_id="",
            crashed=crashed,
            recovered_from=recovered.id if recovered is not None else None,
            resume_after=self.resume_after,
        )
        self._registered = frozenset(r["id"] for r in self.state.sql("SELECT id FROM strategies"))
        # an unreadable split ends the start: a book that miscounts its own
        # shares would buy them again
        self._splits = load_corporate_actions(
            self.lake, traded_tickers(self.state, [b.portfolio_id for b in self.books])
        )
        stamp = f"{self.session.isoformat()}.{os.getpid()}.{int(self.clock.now().timestamp())}"
        for book in self.books:
            if book.broker is None:
                report.lost_orders[book.id] = end_lost_orders(
                    self.state, book.portfolio_id, clock=self.clock
                )
                broker: Broker = IntradaySimBroker(
                    ledger_portfolio(
                        self.state,
                        book.portfolio_id,
                        book.initial_cash,
                        self._splits,
                        on=self.session,
                    ),
                    fill=book.fill,
                    cost_model=book.cost_model,
                    interval=self.interval,
                    session_key=book.session_key,
                    clock=self.clock,
                    order_prefix=f"sim-{book.id}-{stamp}",
                    usual_volume=self._usual_volume,
                )
            else:
                broker = book.broker
            setter = getattr(broker, "set_asset_classes", None)
            if callable(setter):
                setter(self.step.asset_classes)
            self._brokers[book.id] = broker
            self._routers[book.id] = IntradayRouter(
                broker,
                self.state,
                portfolio_id=book.portfolio_id,
                clock=self.clock,
                hold_working=not book.simulated,
                on_reject=self._on_reject(book),
                collar=self._collar(book),
            )
            for fill in ledger_fills(self.state, book.portfolio_id, self._splits, on=self.session):
                self.step.record_fill(
                    book.id, fill.ticker, self._entry(fill.strategy_id, fill.ticker)
                )
                self._last_fill[book.id] = fill.id
        for book in self.books:
            startup = self._routers[book.id].start()
            report.reconciled[book.id] = startup.summary.orders_checked
            if not book.simulated and self.session_window is not None:
                # the engine died before it could end them at the close
                swept = end_working_orders(
                    self._brokers[book.id],
                    self.state,
                    book.portfolio_id,
                    session_over=True,
                    before=self.session_window[0],
                    clock=self.clock,
                )
                if swept.ended:
                    report.swept_orders[book.id] = list(swept.ended)
        self.run_id = self.runs.start(
            self.session, self.mode, pid=os.getpid(), recovered_from=recovered
        )
        report.run_id = self.run_id
        self._last_heartbeat = self.clock.now()
        self._record_start(report)
        self.monitor.start()
        _log.info(
            "engine.started",
            run_id=self.run_id,
            mode=self.mode,
            books=[b.id for b in self.books],
            recovered_from=report.recovered_from,
            resume_after=self.resume_after.isoformat() if self.resume_after else None,
        )
        return report

    def run(self) -> EngineStats:
        """Start (when not started yet), loop until a stop, then shut down."""
        if not self.started:
            self.start()
        status = "stopped"
        error: str | None = None
        try:
            if self._source is not None:
                self._run_replay(self._source)
            else:
                self._run_live()
        except BaseException as exc:
            status, error = "failed", f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self._shutdown(status, error)
        return self.stats

    def stop(self, reason: str = "requested", *, actor: str | None = None) -> None:
        """End :meth:`run` soon. Safe from another thread or a handler."""
        if self._stop.is_set():
            return
        self._stop_reason = reason
        self._stop_actor = actor
        self._stop.set()
        _log.info("engine.stopping", reason=reason, actor=actor)
        if self._runner is not None:
            self._runner.stop()
        elif self._source is not None:
            self._source.close()

    # ---- events -----------------------------------------------------------------------

    def on_event(self, event: StreamEvent) -> None:
        """Feed one event (the runner's subscriber in live mode)."""
        if self._stop.is_set():
            return
        self.stats.events += 1
        self.driver.on_event(event)
        self._check_control()

    def on_bar_close(self, event: BarClose) -> list[RoutedDecision]:
        if self.run_id is None:
            raise RuntimeError("the engine is not started: call start() first")
        if self.resume_after is not None and event.at <= self.resume_after:
            self.stats.skipped_closes += 1
            return []
        self.stats.bar_closes += 1
        self.stats.last_close_at = event.at
        stored = self._write_bars(event)
        for book in self.books:
            self._routers[book.id].on_bar_close(event)
            self._learn_fills(book)
        self._after_marks(event)
        self._poll_halt_feed(event)
        began = self._perf()
        try:
            if stored:
                decisions = self.step.on_bar_close(event)
            else:
                # the strategies read the lake, which misses this close: a
                # decision now would trade on old prices. Flatten still goes
                self.stats.closes_held += 1
                self.step.observe(event)
                decisions = self._flatten_only(event)
        except Exception as exc:
            self.stats.step_errors += 1
            _log.warning("engine.step_failed", close=event.at.isoformat(), error=str(exc))
            decisions = self._flatten_only(event)
        # every book's decision step against the budget (REQ-ADV-ENGINE-13)
        self.monitor.record_decision(self._perf() - began, close_at=event.at)
        routed: list[RoutedDecision] = []
        for decision in decisions:
            try:
                routed.append(self._route(decision, event))
            except Exception as exc:  # one book's failure never stops the others
                self.stats.route_errors += 1
                _log.error(
                    "engine.route_failed",
                    book=decision.book_id,
                    close=event.at.isoformat(),
                    error=str(exc),
                )
        self.runs.heartbeat(
            self.run_id,
            last_close_at=event.at,
            bar_closes=self.stats.bar_closes,
            orders_routed=self.stats.orders_routed,
        )
        self._last_heartbeat = self.clock.now()
        return routed

    # ---- internals --------------------------------------------------------------------

    def _poll_halt_feed(self, event: BarClose) -> None:
        """Exchange halts from the broker's feed into the halt table (ADV8),
        before the step decides on this bar."""
        if self.halt_feed is None:
            return
        from stonks.engine.halt_feed import poll_feed

        at = event.at.astimezone(UTC)
        table = poll_feed(self.halt_feed, self.halts, self.universe, at)
        if table is not self.halts:
            self.halts = table
            self.step.halts = table

    def _run_replay(self, source: StreamingSource) -> None:
        for event in source.stream(self.universe):
            self.on_event(event)
            if self._stop.is_set():
                break
        self.driver.finish(drain=source.finite and not self._stop.is_set())

    def _run_live(self) -> None:
        runner = self._runner
        assert runner is not None
        runner.subscribers.append(self.on_event)
        filled: list[Any] | None = getattr(runner, "gap_subscribers", None)
        if filled is not None:
            filled.append(self._store_filled)
        try:
            runner.run()
        finally:
            runner.subscribers.remove(self.on_event)
            if filled is not None:
                filled.remove(self._store_filled)
        # dispatch what has closed, keep the bar in progress
        self._stop.clear()
        self.driver.finish(drain=False)
        self._stop.set()

    def _check_control(self) -> None:
        now = self.clock.now()
        if self.control is not None and self.control.stop_requested():
            request = self.control.stop_request()
            self.stop(
                (request.reason if request and request.reason else "stop requested"),
                actor=request.actor if request is not None else None,
            )
        elif self.stop_at is not None and now >= self.stop_at:
            self.stop("session over", actor=ENGINE_ACTOR)
        if (
            self.run_id is not None
            and self._last_heartbeat is not None
            and now - self._last_heartbeat >= HEARTBEAT_EVERY
        ):
            self.runs.heartbeat(self.run_id)
            self._last_heartbeat = now

    def _write_bars(self, event: BarClose) -> bool:
        """Write the closed bars before the decision reads them. ``False``
        when the write failed (the app's write lane was busy)."""
        # a delayed bar never reaches the lake (``streaming.writer``)
        bars = [b for b in event.bars if not b.delayed]
        if self.bar_store is None or not bars:
            return True
        from stonks.store.bar_writes import stream_tag
        from stonks.streaming.writer import bars_frame

        try:
            with stream_tag(self.bar_store):
                self.bar_store.upsert(bars_frame(bars, self.interval))
        except Exception as exc:  # the runner's writer and the backfill retry it
            _log.warning("engine.bar_write_failed", close=event.at.isoformat(), error=str(exc))
            return False
        return True

    def _entry(self, owner: str | None, ticker: str) -> str | None:
        """The strategy entry behind a ledger owner, which names no ticker."""
        entry = f"{owner}@{ticker}"
        return entry if entry in self.step.strategies else owner

    def _learn_fills(self, book: EngineBook) -> None:
        for fill in ledger_fills(
            self.state,
            book.portfolio_id,
            self._splits,
            on=self.session,
            after_id=self._last_fill[book.id],
        ):
            owner = self._owner.get(fill.client_id, fill.strategy_id)
            self.step.record_fill(book.id, fill.ticker, self._entry(owner, fill.ticker))
            self._last_fill[book.id] = fill.id

    # ---- intraday risk (21.3.2) and P&L (21.3.3) ---------------------------------------

    def _after_marks(self, event: BarClose) -> None:
        """After the fills of a bar close: intraday P&L, each book's marked
        value and loss limit, the halts in force, and the kill switch's
        cancels. A failure here is logged; it never stops the loop."""
        from stonks.production.intraday_halts import event_verdict, trip_intraday_loss
        from stonks.production.rules._intraday import IntradayContext

        at = event.at.astimezone(UTC)
        if self.pnl is not None:
            try:
                self.pnl.on_bar_close(event)
            except Exception as exc:
                _log.warning("engine.pnl_failed", close=at.isoformat(), error=str(exc))
        marks = {**self.step.marks, **{b.ticker: b.close for b in event.bars}}
        last_bar = {
            **self.step.last_bar_at,
            **{b.ticker: self.step.price_time(b, at) for b in event.bars},
        }
        stale = self._stream_stale()
        for book in self.books:
            try:
                portfolio = self.book_portfolio(book.id)
                value = _marked_value(portfolio.cash, portfolio.positions, marks)
                equity = [(t, v) for t, v in self._equity[book.id] if t.date() == at.date()]
                sent = [t for t in self._sent[book.id] if t.date() == at.date()]
                self._sent[book.id] = sent
                self._intraday[book.id] = IntradayContext(
                    now=at,
                    equity_marks=tuple(equity),
                    last_bar_at=last_bar,
                    sent_at=tuple(sent),
                    stream_stale=stale,
                )
                if value is not None:
                    equity.append((at, value))
                self._equity[book.id] = equity
                ctx = self.step.risk_context(book.spec, portfolio, marks, at)
                if ctx is not None and value is not None:
                    halt = trip_intraday_loss(
                        self.state, book.portfolio_id, ctx, notify=self._notify_halts
                    )
                    if halt is not None:
                        self.stats.halts_tripped += 1
                        self._record_halt(book, halt)
                verdict = event_verdict(self.state, book.portfolio_id, now=at)
                self._verdicts[book.id] = verdict
                if verdict.cancel_working:
                    self._cancel_working(book)
            except Exception as exc:
                _log.warning(
                    "engine.intraday_risk_failed",
                    book=book.id,
                    close=at.isoformat(),
                    error=str(exc),
                )

    def _stream_stale(self) -> bool:
        """The live stream has no fresh prices (reconnecting or failed)."""
        health = getattr(self._runner, "health", None)
        return health is not None and health.state in ("backoff", "connecting", "failed")

    def _cancel_working(self, book: EngineBook) -> None:
        from stonks.execution.cancel import cancel_working_orders

        summary = cancel_working_orders(
            self._brokers[book.id],
            self.state,
            portfolio_id=book.portfolio_id,
            now=self.clock.now(),
        )
        self.stats.orders_cancelled += len(summary.cancelled)
        if summary.cancelled:
            _log.warning(
                "engine.kill_switch_cancelled", book=book.id, orders=list(summary.cancelled)
            )

    def _gate_halts(self, decision: StepDecision) -> list[Order]:
        """The decision's orders the halts in force let through: trip the
        order burst halt first (the rate cap dropped an opening order), then
        read the halts again and gate."""
        from stonks.production.demotions import demoted_in_portfolio
        from stonks.production.intraday_halts import (
            event_verdict,
            gate_event_orders,
            trip_intraday_runaway,
        )
        from stonks.production.new_strategy_watch import notify_rule_hits
        from stonks.production.strategy_stops import gate_stopped, stopped_strategies

        book = next(b for b in self.books if b.id == decision.book_id)
        at = decision.at.astimezone(UTC)
        verdict = self._verdicts.get(book.id)
        adjustments = decision.result.adjustments if decision.result is not None else []
        if adjustments:
            halt = trip_intraday_runaway(
                self.state,
                book.portfolio_id,
                adjustments,
                on=at.date(),
                notify=self._notify_halts,
            )
            # REQ-STRAT-MON-6: the admin who approved a new strategy hears of it
            if self._notify_halts:
                notify_rule_hits(
                    self.state, book.portfolio_id, adjustments, decision.result, on=at.date()
                )
            if halt is not None:
                self.stats.halts_tripped += 1
                self._record_halt(book, halt)
                verdict = event_verdict(self.state, book.portfolio_id, now=at)
                self._verdicts[book.id] = verdict
        # the ledger, the stops and the P&L know the strategy, not its ticker
        orders = [
            replace(o, strategy_id=strategy_base(o.strategy_id))
            if o.strategy_id is not None and "@" in o.strategy_id
            else o
            for o in decision.orders
        ]
        orders = self._gate_gaps(book, orders, at)
        stopped = stopped_strategies(self.state, (book.portfolio_id,))
        # REQ-EXEC-X-11: nor does one moved back to On trial, in a paper book
        stopped |= demoted_in_portfolio(self.state, book.portfolio_id)
        if stopped and orders:
            # PORT5: a strategy stopped in this portfolio opens nothing
            orders, dropped = gate_stopped(orders, stopped)
            if dropped:
                self.stats.orders_halted += len(dropped)
                _log.warning(
                    "engine.strategy_stopped",
                    book=book.id,
                    orders=[o.client_id for o in dropped],
                )
        if verdict is None or verdict.mode is None or not orders:
            return orders
        positions = self.book_portfolio(book.id).positions
        kept, blocked = gate_event_orders(orders, verdict, positions)
        if blocked:
            self.stats.orders_halted += len(blocked)
            _log.warning(
                "engine.orders_halted",
                book=book.id,
                mode=verdict.mode,
                orders=[o.client_id for o in blocked],
                reasons=list(verdict.reasons),
            )
        return kept

    def _gate_gaps(self, book: EngineBook, orders: list[Order], at: datetime) -> list[Order]:
        """Without the opening orders on tickers that miss minutes of the
        running session (REQ-LEAD-LIVE-10). Closes always go on."""
        from stonks.streaming.gaps import split_gap_orders

        marked = self._marked()
        if not marked or not orders:
            return orders
        kept, held = split_gap_orders(orders, marked, self.book_portfolio(book.id).positions)
        if held:
            self.stats.orders_gap_held += len(held)
            _log.warning(
                "engine.orders_wait_for_missing_minutes",
                book=book.id,
                close=at.isoformat(),
                tickers=sorted({o.ticker for o in held}),
            )
        return kept

    def _store_filled(self, bars: list[StreamBar]) -> None:
        """Bars that filled a gap, into the lake the step reads."""
        if self.bar_store is None:
            return
        from stonks.store.bar_writes import stream_tag
        from stonks.streaming.writer import bars_frame

        same = [b for b in bars if b.interval == self.interval]
        if same:
            with stream_tag(self.bar_store):
                self.bar_store.upsert(bars_frame(same, self.interval))

    def _flatten_only(self, event: BarClose) -> list[StepDecision]:
        """The flatten orders of every book in its flatten window, for a bar
        where the step failed: an intraday book still ends the day flat."""
        at = event.at.astimezone(UTC)
        as_of = (at - self.interval.to_timedelta()).replace(tzinfo=None)
        marks = self.step.marks
        classes = self.step.asset_classes
        out: list[StepDecision] = []
        for book in self.books:
            rules = book.spec.sessions
            if rules is None or not rules.flatten_at_close:
                continue
            rulebook = SessionRulebook(rules, halts=self.halts)
            positions = self.book_portfolio(book.id).positions
            orders = flatten_orders(
                positions,
                lambda t, rb=rulebook: rb.state(at, t, asset_class=classes.get(t)),
                portfolio_id=book.portfolio_id,
                prices=marks,
                market_minutes=rules.flatten_market_minutes,
            )
            if orders:
                orders = [
                    self.step.with_interval(replace(o, decision_price=marks.get(o.ticker)))
                    for o in orders
                ]
                flat = sorted({o.ticker for o in orders})
                out.append(StepDecision(book.id, at, as_of, orders, flattened=flat))
        return out

    def _route(self, decision: StepDecision, event: BarClose | None = None) -> RoutedDecision:
        router = self._routers[decision.book_id]
        orders = []
        owners: dict[str, str] = {}
        attempt: Callable[[Order], Order | None] | None = getattr(router, "flatten_attempt", None)
        for gated in self._gate_halts(decision):
            order: Order | None = gated
            if gated.strategy_id == FLATTEN_STRATEGY_ID and attempt is not None:
                # an unfilled or refused flatten is re-priced and sent again
                order = attempt(gated)
            if order is None:
                continue
            self._owner[order.client_id] = order.strategy_id
            if order.strategy_id is not None and order.strategy_id not in self._registered:
                # orders.strategy_id references the registry: a catalog
                # strategy or a flatten order is stored without one, and
                # its owner goes to orders.strategy_owner (REQ-ADV-PROC-8)
                owners[order.client_id] = order.strategy_id
                order = replace(order, strategy_id=None)
            orders.append(self._with_expected_cost(order, event))
        acks = router.route(orders, owners=owners)
        if decision.flattened:
            self._record_flatten(decision, sent=[a.client_id for a in acks if a.status == "sent"])
        s = self.stats
        s.decisions += 1
        s.orders_routed += len(acks)
        s.flatten_orders += sum(1 for o in decision.orders if o.strategy_id == "flatten")
        for ack in acks:
            if ack.status == "sent":
                s.orders_sent += 1
                self._sent[decision.book_id].append(decision.at.astimezone(UTC))
                if event is not None:
                    self.monitor.record_order(event, self.clock.now())
            elif ack.status == "known":
                s.orders_known += 1
            elif ack.status == "held":
                s.orders_held += 1
            else:
                s.orders_rejected += 1
        routed = RoutedDecision(decision, acks)
        for subscriber in self.decision_subscribers:
            subscriber(routed)
        return routed

    def _with_expected_cost(self, order: Order, event: BarClose | None) -> Order:
        """``order`` with what a backtest expects it to cost."""
        price = order.decision_price
        if self._expected_costs is None or order.expected_cost_bps is not None or not price:
            return order
        from stonks.backtest.costs import Trade
        from stonks.production.tca import expected_cost_bps

        bar = event.bar(order.ticker) if event is not None else None
        volume = float(bar.volume) if bar is not None and bar.coverage == "full" else None
        if volume is None and self._usual_volume is not None and bar is not None:
            volume = self._usual_volume(order.ticker, bar.timestamp)
        trade = Trade(
            ticker=order.ticker,
            side=order.side,
            quantity=order.quantity,
            price=price,
            asset_class=self.step.asset_classes.get(order.ticker, "equity"),  # type: ignore[arg-type]
            bar_volume=volume,
        )
        return replace(order, expected_cost_bps=expected_cost_bps(self._expected_costs, trade))

    def intraday_context(self, book_id: str) -> IntradayContext | None:
        """The intraday risk state ``book_id`` decided on last."""
        return self._intraday.get(book_id)

    def marked_tickers(self) -> frozenset[str]:
        """The tickers that miss minutes of the session now."""
        return frozenset(self._marked())

    # ---- history (REQ-ADV-IMON-12) -------------------------------------------------

    def _record_start(self, report: StartReport) -> None:
        request = self.control.take_start_request() if self.control is not None else None
        if request is not None:
            actor, reason = request.actor, request.reason or "start requested"
        elif self.mode == "replay":
            actor, reason = ENGINE_ACTOR, "replay of a recording"
        else:
            actor, reason = ENGINE_ACTOR, "started without a request (python -m stonks.engine run)"
        self.history.record(
            "start",
            actor=actor,
            reason=reason,
            run_id=self.run_id,
            details={
                "mode": self.mode,
                "session": self.session.isoformat(),
                "books": [b.id for b in self.books],
                "recovered_from": report.recovered_from,
                "crashed_runs": [r.id for r in report.crashed],
            },
        )
        for row in self.history.list(kinds=("halt",), limit=500):
            halt_id = row.details.get("halt_id")
            if isinstance(halt_id, int):
                self._halts_recorded.add(halt_id)

    def _record_halt(self, book: EngineBook, halt: Any) -> None:
        if halt.id in self._halts_recorded:
            return
        self._halts_recorded.add(halt.id)
        self.history.record(
            "halt",
            actor=str(getattr(halt, "tripped_by", "") or ENGINE_ACTOR),
            reason=str(halt.reason),
            run_id=self.run_id,
            book_id=book.id,
            portfolio_id=book.portfolio_id,
            details={"halt_id": halt.id, "kind": halt.kind, "halt": halt.halt},
        )

    def _record_flatten(self, decision: StepDecision, *, sent: list[str]) -> None:
        book = next(b for b in self.books if b.id == decision.book_id)
        self.history.record(
            "flatten",
            actor=ENGINE_ACTOR,
            reason="the book's flatten window before the close",
            run_id=self.run_id,
            book_id=book.id,
            portfolio_id=book.portfolio_id,
            at=decision.at,
            details={"tickers": list(decision.flattened), "orders": sent},
        )

    def _shutdown(self, status: str, error: str | None) -> None:
        if self.pnl is not None:
            try:
                self.pnl.finish()
            except Exception as exc:
                _log.warning("engine.pnl_finish_failed", error=str(exc))
        for book in self.books:
            broker = self._brokers.get(book.id)
            if broker is None:
                continue
            try:
                self._end_orders(book, broker)
            except Exception as exc:
                _log.warning("engine.final_reconcile_failed", book=book.id, error=str(exc))
        if self.run_id is not None:
            # the checkpoint: the last bar close this run handled
            self.runs.heartbeat(
                self.run_id,
                last_close_at=self.stats.last_close_at,
                bar_closes=self.stats.bar_closes,
                orders_routed=self.stats.orders_routed,
            )
            self.runs.finish(
                self.run_id,
                "failed" if status == "failed" else "stopped",
                error=error,
                summary={
                    **self.stats.snapshot(),
                    "stop_reason": self._stop_reason,
                    "stopped_by": self._stop_actor,
                    "on_stop_orders": self.on_stop_orders,
                    "handler_errors": dict(self.driver.stats.handler_errors),
                },
            )
        if self.run_id is not None:
            self.history.record(
                "stop",
                actor=self._stop_actor or ENGINE_ACTOR,
                reason=(f"failed: {error}" if status == "failed" else None)
                or self._stop_reason
                or "the source ended",
                run_id=self.run_id,
                details={"status": status, **self.stats.snapshot()},
            )
        self.monitor.stop()
        _log.info(
            "engine.stopped",
            run_id=self.run_id,
            status=status,
            reason=self._stop_reason,
            actor=self._stop_actor,
            **self.stats.snapshot(),
        )

    def _session_over(self) -> bool:
        """Whether no day order can work any more: past the close, or (with
        no session window) the source ended by itself."""
        if self.session_window is not None:
            return self.clock.now() >= self.session_window[1]
        return not self._stop.is_set()

    def _end_orders(self, book: EngineBook, broker: Broker) -> None:
        """Reconcile ``book`` one last time and end its working orders: all
        of them after the close, what ``on_stop_orders`` says before it.
        A simulated book's orders always end with the process."""
        over = self._session_over()
        pending: list[EngineOrder] = open_engine_orders(self.state, book.portfolio_id)
        if book.simulated:
            expire = getattr(broker, "expire_open", None)
            if callable(expire):
                expire("session_end")
        reconcile_orders(broker, self.state, now=self.clock.now(), portfolio_id=book.portfolio_id)
        if book.simulated:
            self.stats.orders_ended += len(explain_ended(self.state, pending, session_over=over))
            return
        if not over and self.on_stop_orders == "keep":
            if pending:
                _log.info("engine.orders_kept", book=book.id, orders=[o.client_id for o in pending])
            return
        out = end_working_orders(
            broker,
            self.state,
            book.portfolio_id,
            session_over=over,
            openings_only=not over and self.on_stop_orders == "cancel_openings",
            clock=self.clock,
        )
        self.stats.orders_ended += len(out.ended)

    def _collar(self, book: EngineBook) -> PriceCollar | None:
        """The price band of ``book``'s risk policy, at the engine's last
        bar closes (``None``: no policy, or the band is off)."""
        if book.spec.risk is None or not band_is_on(book.spec.risk):
            return None
        return PriceCollar(
            book.spec.risk,
            portfolio=lambda: self.book_portfolio(book.id),
            marks=lambda: self.step.marks,
            portfolio_id=book.portfolio_id,
        )

    def _on_reject(self, book: EngineBook) -> Callable[[RejectedOrder], None] | None:
        """Tells the book's owner about a refused order (live runs only: a
        replay trades the real portfolio ids on a copy of the state)."""
        if self.mode != "live" or not self._notify_halts:
            return None
        from stonks.engine.order_words import notify_engine_reject

        def tell(order: RejectedOrder) -> None:
            on = self.clock.now().astimezone(UTC).date()
            notify_engine_reject(self.state, book.portfolio_id, order, on=on)

        return tell


def _marked_value(
    cash: float, positions: Mapping[str, float], marks: Mapping[str, float]
) -> float | None:
    """Cash plus positions at their marks, ``None`` when a holding has no
    mark (an unknown value never reads as a loss)."""
    value = float(cash)
    for ticker, quantity in positions.items():
        if not quantity:
            continue
        mark = marks.get(ticker)
        if mark is None:
            return None
        value += float(quantity) * float(mark)
    return value


# ---- building from settings ------------------------------------------------------------


def session_window(calendar: str, session: date) -> tuple[datetime, datetime] | None:
    """The open and close of ``session`` on ``calendar`` (aware UTC)."""
    from stonks.scheduling.calendar import get_calendar

    s = get_calendar(calendar).session(session)
    return None if s is None else (s.open, s.close)


def engine_universe(settings: Settings) -> list[str]:
    """The tickers the engine decides on: each book's own, plus
    ``[engine] universe`` (else ``[streaming] tickers``) when it is set or a
    book names none."""
    cfg = settings.engine
    shared = list(cfg.universe)
    if not shared and any(not b.tickers for b in cfg.books):
        shared = list(settings.streaming.tickers)
    return list(dict.fromkeys([*shared, *(t for b in cfg.books for t in b.tickers)]))


def engine_strategies(settings: Settings) -> list[str]:
    """The strategy names of every book, each once."""
    return list(dict.fromkeys(n for b in settings.engine.books for n in b.strategies))


def resolve_strategies(
    names: Sequence[str], state: SqliteState, settings: Settings
) -> dict[str, Strategy]:
    """Registry ids load the registered strategy (its params and fitted
    state). Any other name is a catalog strategy with default params.
    ``name@TICKER`` is that strategy trading ``TICKER``."""
    from stonks.lab.catalog import resolve_strategy
    from stonks.registry.store import StrategyRegistry

    registry = StrategyRegistry(state, settings.registry.artifacts_dir)
    known = {r["id"] for r in state.sql("SELECT id FROM strategies")}
    out: dict[str, Strategy] = {}
    for name in names:
        base, _, ticker = name.partition("@")
        if base not in known:
            out[name] = resolve_strategy(base)({"ticker": ticker} if ticker else {})  # type: ignore[call-arg]
        elif ticker:
            stored = registry.load(base)
            params = dict(stored.params)  # type: ignore[attr-defined]
            out[name] = type(stored)({**params, "ticker": ticker})  # type: ignore[call-arg]
        else:
            out[name] = registry.load(base)
    return out


BrokerFactory = Callable[["Settings", str], Broker]


def ibkr_intraday_broker(settings: Settings, portfolio_id: str) -> Broker:
    """The IBKR adapter of ``portfolio_id``'s gateway, sending day orders."""
    from stonks.execution.brokers.ibkr.factory import connect_ibkr

    state = SqliteState(settings.state.path)
    try:
        broker = connect_ibkr(
            settings.brokers.ibkr,
            portfolio_id=portfolio_id,
            role="tick",
            state=state,
            lake_path=settings.lake.path,
        )
    except Exception:
        state.close()
        raise
    broker.on_close(state.close)
    broker.intraday = True
    return broker  # type: ignore[return-value]


def build_engine(
    settings: Settings,
    *,
    lake: Any,
    state: SqliteState,
    session: date,
    source: StreamingSource | None = None,
    runner: LiveRunner | None = None,
    clock: Clock = SYSTEM_CLOCK,
    control: EngineControl | None = None,
    brokers: Mapping[str, BrokerFactory] | None = None,
    strategies: Mapping[str, Strategy] | None = None,
    write_bars: bool | None = None,
) -> EngineProcess:
    """An :class:`EngineProcess` from ``[engine]``. One strategy set is
    shared by every book (each book trades its own listed strategies)."""
    from stonks.backtest.tax_facts import with_tax_facts
    from stonks.engine.book_checks import (
        book_risk,
        check_day_trading,
        check_delayed_quotes,
        check_real_money_gate,
        check_sleeves,
        reported_account,
    )
    from stonks.engine.book_defaults import tightened
    from stonks.features.usual_volume import UsualVolume

    cfg = settings.engine
    if not cfg.books:
        raise ValueError("the engine has no intraday portfolio")
    # every ticker has one owner when a portfolio is shared (ADV10)
    sleeves = check_sleeves(state, cfg.books)
    # real money only after the paper checklist (REQ-LEAD-INTRA-4)
    check_real_money_gate(state, cfg.books)
    interval = Interval.parse(cfg.interval)
    universe = engine_universe(settings)
    if not universe:
        raise ValueError("[engine] has no universe and [streaming] no tickers")
    # the market taxes a daily paper fill and a backtest charge too (P21)
    cost_settings = with_tax_facts(settings.backtest.costs, lake, universe, end=session)
    costs = cost_settings.build()
    splits = load_corporate_actions(
        lake, traded_tickers(state, [b.portfolio_id for b in cfg.books])
    )
    factories: dict[str, BrokerFactory] = {"ibkr": ibkr_intraday_broker, **(brokers or {})}
    names = engine_strategies(settings)
    pool = (
        dict(strategies) if strategies is not None else resolve_strategies(names, state, settings)
    )
    books: list[EngineBook] = []
    for b in cfg.books:
        weights = {n: 1.0 / len(b.strategies) for n in b.strategies}
        # ``[production.risk]`` (the caps and the intraday rules,
        # ``[production.risk.rules.intraday_*]``, 21.3.2) tightened by the
        # owner's, the portfolio's and each follow's limits, as the daily run
        risk, follows = book_risk(state, b.portfolio_id, b.strategy_ids, settings.production.risk)
        risk = tightened(risk, b.loss_limit, b.close_at_limit)
        risk_overrides = {
            n: tightened(follows[strategy_base(n)], b.loss_limit, b.close_at_limit)
            for n in b.strategies
            if strategy_base(n) in follows
        }
        spec = StepBook(
            id=b.id,
            portfolio_id=b.portfolio_id,
            construction=b.construction,
            risk=risk,
            risk_overrides=risk_overrides,
            strategy_weights=weights,
            sessions=b.sessions,
            tickers=sleeves.get(b.portfolio_id) or (frozenset(b.tickers) if b.tickers else None),
            coin_currency=coin_settings(state, b.portfolio_id).quote_currency,
        )
        broker = None if b.broker == "simulated" else factories[b.broker](settings, b.portfolio_id)
        paper = coin_costs(state, b.portfolio_id, cost_settings) if broker is None else None
        books.append(
            EngineBook(
                spec=spec,
                broker=broker,
                initial_cash=b.initial_cash,
                # a paper book pays what a backtest pays
                cost_model=paper.build() if paper is not None else None,
            )
        )
    # the day trading rule each book's broker applies (ENGINE-12, INTRA-6)
    reported = {b.id: reported_account(b.broker) for b in books if b.broker is not None}
    check_day_trading(
        state,
        cfg.books,
        settings.production.risk.rules.account_rules,
        splits,
        on=session,
        equity={k: v[0] for k, v in reported.items()},
        spare={k: v[1] for k, v in reported.items()},
    )
    # delayed quotes never reach a real-money book (ADV5)
    delayed = check_delayed_quotes(
        settings.streaming.accept_delayed_quotes,
        state,
        cfg.books,
        real_money_brokers=[
            b.id for b in books if b.broker is not None and getattr(b.broker, "real_money", False)
        ],
    )
    window = session_window(cfg.calendar, session)
    stop_at = window[1] + timedelta(minutes=cfg.stop_after_close_minutes) if window else None
    live = runner is not None
    bar_store = None
    if write_bars if write_bars is not None else live:
        bar_store = getattr(lake, "bar_store", None)
    from stonks.engine.status import EngineStatusStore

    pnl = None
    if settings.production.intraday_pnl.enabled:
        from stonks.production.intraday_pnl import IntradayPnlTracker, lake_reference_prices

        pnl = IntradayPnlTracker(
            state,
            [b.portfolio_id for b in books],
            actions_for=lambda tickers: load_corporate_actions(lake, tickers),
            reference_prices=lake_reference_prices(lake),
            settings=settings.production.intraday_pnl,
            clock=clock,
            # a real broker's account may hold the owner's own shares: the
            # P&L sees the book's managed view, as book_portfolio does
            managed=[b.portfolio_id for b in books if not b.simulated],
        )
    return EngineProcess(
        strategies={n: pool[n] for n in names},
        books=books,
        lake=lake,
        state=state,
        universe=universe,
        session=session,
        source=source,
        runner=runner,
        clock=clock,
        interval=interval,
        control=control,
        stop_at=stop_at if live else None,
        threshold=cfg.threshold,
        stale_after=timedelta(seconds=cfg.stale_after_seconds)
        if live and cfg.stale_after_seconds
        else None,
        bar_store=bar_store,
        status=EngineStatusStore(settings.state.path),
        calendar=cfg.calendar,
        publish_seconds=settings.streaming.monitor.publish_seconds,
        pnl=pnl,
        accept_delayed=delayed,
        delayed_lag=timedelta(seconds=settings.streaming.delayed_lag_seconds),
        halt_feed=broker_halt_feed(books) if live and cfg.halt_feed else None,
        crash_limit=CrashLimit(cfg.crash_limit, timedelta(minutes=cfg.crash_window_minutes)),
        decision_budget=cfg.decision_budget_seconds,
        session_window=window,
        on_stop_orders=cfg.on_stop_orders,
        usual_volume=UsualVolume(lake, interval=interval).at,
        expected_costs=costs,
        listed=listed_tickers(universe, settings.lab.benchmark),
    )


def broker_halt_feed(books: Sequence[EngineBook]) -> HaltFeed | None:
    """The exchange halt feed of the first book whose broker has one (an
    IBKR gateway: ``halted``), or ``None`` (ADV8)."""
    from stonks.engine.halt_feed import IbkrHaltFeed

    for book in books:
        read = getattr(book.broker, "halted", None)
        if callable(read):
            return IbkrHaltFeed(cast("Callable[[Sequence[str]], Mapping[str, float | None]]", read))
    return None
