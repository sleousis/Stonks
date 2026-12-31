"""Operator drills and the soak report (roadmap 19.11) for the CLI.

- :func:`run_kill_switch_drill_scratch` runs the kill switch drill on a
  fresh scratch state DB in a temporary folder, through the real
  ``HaltService.engage_kill`` (global scope, stop-all), with the simulated
  working-order broker unless a test passes another. No real order is ever
  sent. Afterwards one row goes into ``kill_switch_drills`` in the real
  state DB (unless ``record=False``), which the live stage gates read.
  Nothing else in production is read or written.
- :func:`run_route_drill_scratch` is the same drill over at least three
  routes (REQ-LEAD-BRK-8): one portfolio and one resting order per route,
  one global stop, and the time each route's cancel took. A route that
  does not answer is queued for the retry job within the time limit.
- :func:`live_soak_report` reads the paper soak report of one portfolio
  from the configured state DB (read-only).
- :func:`reconcile_portfolio` syncs one portfolio's open orders with its
  broker now (the runbooks' manual reconcile).
"""

from __future__ import annotations

import tempfile
import time
from collections.abc import Callable, Collection, Mapping
from datetime import date
from pathlib import Path
from typing import Any

from stonks.accounts import Scope
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.context import AppContext
from stonks.config import BrokersConfig, Settings, StateConfig
from stonks.core.clock import SYSTEM_CLOCK
from stonks.execution.brokers.base import close_broker
from stonks.execution.reconcile import StartupReconcile
from stonks.production.drills import (
    DRILL_ACTOR,
    DRILL_REASON,
    FAR_FROM_MARKET,
    CancelSendP95,
    DrillReport,
    RouteDrillReport,
    RouteLine,
    SimulatedWorkingBroker,
    broker_label,
    cancel_send_p95,
    record_drill,
    run_kill_switch_drill,
    timed_route,
)
from stonks.production.portfolio_broker import open_api_broker, open_portfolio_broker
from stonks.production.soak import SoakReport, soak_report
from stonks.store.state import SqliteState

__all__ = [
    "MIN_ROUTES",
    "cancel_send_figure",
    "live_soak_report",
    "reconcile_portfolio",
    "run_kill_switch_drill_scratch",
    "run_route_drill_scratch",
]

#: The fewest routes a route drill runs over (REQ-LEAD-BRK-8).
MIN_ROUTES = 3


def run_kill_switch_drill_scratch(
    settings: Settings,
    *,
    broker: object | None = None,
    ticker: str = "AAPL.US",
    reference_price: float = 100.0,
    cancel_timeout: float = 10.0,
    record: bool = True,
    ran_by: str = DRILL_ACTOR,
    portfolio_id: str | None = None,
) -> DrillReport:
    """The drill on a throwaway copy of the schema, then its record.

    ``settings`` only lends everything but the state path, which points into
    a temporary folder deleted afterwards. With ``record`` the outcome,
    passed or failed, is stored in the real state DB under ``ran_by``.
    ``portfolio_id`` ties the record to one portfolio; ``None`` is a drill
    of the global kill switch, which counts for every portfolio. An unknown
    ``portfolio_id`` raises :class:`ValueError` before the drill runs."""
    if record and portfolio_id is not None:
        with AppContext(settings).state() as state:
            state.migrate()
            if not state.sql("SELECT 1 FROM portfolios WHERE id = ?", [portfolio_id]):
                raise ValueError(f"no such portfolio: {portfolio_id}")
    report = _scratch_drill(
        settings,
        broker=broker,
        ticker=ticker,
        reference_price=reference_price,
        cancel_timeout=cancel_timeout,
    )
    if record:
        with AppContext(settings).state() as state:
            state.migrate()
            record_drill(state, report, ran_by=ran_by, portfolio_id=portfolio_id)
    return report


def cancel_send_figure(
    settings: Settings, *, portfolio_id: str | None = None
) -> CancelSendP95 | None:
    """The 95th percentile of the cancel send times the recorded drills
    measured (REQ-EXEC-BRK-17), read from the real state DB."""
    with AppContext(settings).state() as state:
        state.migrate()
        return cancel_send_p95(state, portfolio_id=portfolio_id)


def _scratch_drill(
    settings: Settings,
    *,
    broker: object | None,
    ticker: str,
    reference_price: float,
    cancel_timeout: float,
) -> DrillReport:
    from stonks.app.halts import HaltService, KillSwitchRequest

    drill_broker: Any = broker if broker is not None else SimulatedWorkingBroker()
    with tempfile.TemporaryDirectory(prefix="stonks-drill-", ignore_cleanup_errors=True) as tmp:
        # no broker of ``[brokers]`` either: the drill never opens a real one
        scratch = settings.model_copy(
            update={
                "state": StateConfig(path=Path(tmp) / "state.sqlite"),
                "brokers": BrokersConfig(),
            }
        )
        context = AppContext(scratch)

        def lookup(portfolio_id: str) -> object | None:
            """The kill switch's own rule, with the drill's broker in place
            of the linked connection."""
            with context.state() as state:
                return open_portfolio_broker(
                    scratch, state, portfolio_id, session="api", trader=lambda _: drill_broker
                )

        service = HaltService(context, brokers=lookup)

        def engage(_state: SqliteState) -> int:
            view = service.engage_kill(
                Scope.service("drill"),
                KillSwitchRequest(scope="global", buys_only=False, reason=DRILL_REASON),
            )
            return view.id

        with context.state() as state:
            state.migrate()
            # the drill's portfolio trades at a broker, like a linked one
            state.execute(
                "UPDATE portfolios SET kind = 'broker' WHERE id = ?", [DEFAULT_PORTFOLIO_ID]
            )
            return run_kill_switch_drill(
                state,
                drill_broker,
                ticker=ticker,
                reference_price=reference_price,
                engage=engage,
                cancel_timeout=cancel_timeout,
            )


def run_route_drill_scratch(
    settings: Settings,
    *,
    routes: Mapping[str, object] | None = None,
    route_seconds: float | None = None,
    silent: Collection[str] = (),
    ticker: str = "AAPL.US",
    reference_price: float = 100.0,
    record: bool = True,
    ran_by: str = DRILL_ACTOR,
) -> RouteDrillReport:
    """The kill switch drill over several routes, on a scratch state.

    ``routes`` names each route's broker (default: three simulated working
    brokers). Each gets its own portfolio with one buy limit far below the
    market, then one global stop-all runs through ``HaltService`` with the
    time limit ``route_seconds`` (default the kill switch's own). A route in
    ``silent`` is expected not to answer: its line passes when its order is
    queued for the retry job in time. Any other route passes when the
    broker cancelled its order within the limit. A broker in ``live`` mode
    or fewer than :data:`MIN_ROUTES` routes raise :class:`ValueError`
    before anything runs. The run is recorded, passed or failed, like the
    one-route drill."""
    from stonks.app.halts import ROUTE_SECONDS

    brokers: dict[str, object] = (
        dict(routes)
        if routes is not None
        else {name: SimulatedWorkingBroker() for name in ("route_1", "route_2", "route_3")}
    )
    if len(brokers) < MIN_ROUTES:
        raise ValueError(f"the route drill needs at least {MIN_ROUTES} routes")
    live = [name for name, b in brokers.items() if getattr(b, "mode", None) == "live"]
    if live:
        raise ValueError(f"the drill never runs against a live broker: {', '.join(live)}")
    limit = ROUTE_SECONDS if route_seconds is None else route_seconds
    try:
        report = _scratch_route_drill(
            settings, brokers, limit, set(silent), ticker=ticker, reference_price=reference_price
        )
    finally:
        _release(brokers)
    if record:
        with AppContext(settings).state() as state:
            state.migrate()
            record_drill(state, report, ran_by=ran_by)
    return report


def _release(brokers: Mapping[str, object]) -> None:
    """Let a silent drill route answer, so its worker ends."""
    for broker in brokers.values():
        release = getattr(broker, "release", None)
        if release is not None:
            release.set()


def _scratch_route_drill(
    settings: Settings,
    brokers: dict[str, object],
    limit: float,
    silent: set[str],
    *,
    ticker: str,
    reference_price: float,
) -> RouteDrillReport:
    from stonks.accounts import Scope
    from stonks.accounts.models import DEFAULT_OWNER_ID
    from stonks.accounts.portfolios import PortfolioRepository
    from stonks.accounts.users import UserRepository
    from stonks.app.halts import HaltService, KillSwitchRequest
    from stonks.core.types import Order
    from stonks.execution.cancel import working_order_ids
    from stonks.production.drills import _record_pending

    started = SYSTEM_CLOCK.now()
    timed = {name: timed_route(b) for name, b in brokers.items()}
    with tempfile.TemporaryDirectory(prefix="stonks-drill-", ignore_cleanup_errors=True) as tmp:
        scratch = settings.model_copy(
            update={"state": StateConfig(path=Path(tmp) / "state.sqlite")}
        )
        context = AppContext(scratch)
        placed: dict[str, tuple[str, str]] = {}
        with context.state() as state:
            state.migrate()
            owner = Scope.for_user(UserRepository(state).get(DEFAULT_OWNER_ID))
            portfolios = PortfolioRepository(state)
            for i, name in enumerate(timed):
                pid = portfolios.create(owner, name=f"drill {name}").id
                client_id = f"drill-{i}-{name}"[:60]
                order = Order(
                    client_id=client_id,
                    ticker=ticker,
                    side="buy",
                    quantity=1,
                    order_type="limit",
                    limit_price=round(reference_price * FAR_FROM_MARKET, 2),
                    portfolio_id=pid,
                    decision_price=reference_price,
                    time_in_force="day",
                    position_effect="open",
                )
                _record_pending(state, order, pid)
                brokers[name].place_order(order)  # type: ignore[attr-defined]
                placed[name] = (pid, client_id)
        by_portfolio = {pid: timed[name] for name, (pid, _) in placed.items()}
        service = HaltService(context, brokers=by_portfolio.get, route_seconds=limit)
        t0 = time.monotonic()
        view = service.engage_kill(
            Scope.service("drill"),
            KillSwitchRequest(scope="global", buys_only=False, reason=DRILL_REASON),
        )
        engage_seconds = round(time.monotonic() - t0, 3)
        lines: list[RouteLine] = []
        with context.state() as state:
            pending = set(view.cancels_pending)
            for name, (pid, client_id) in placed.items():
                at = timed[name].cancelled_at
                seconds = None if at is None else round(at - t0, 3)
                row = state.sql("SELECT status FROM orders WHERE client_id = ?", [client_id])
                ledger = row[0]["status"] if row else "missing"
                # the broker took the cancel in time and the ledger follows
                cancelled = seconds is not None and seconds <= limit and ledger == "cancelled"
                queued = client_id in pending and client_id in working_order_ids(state, pid)
                expect_silent = name in silent
                ok = queued if expect_silent else cancelled
                if cancelled:
                    detail = f"cancelled in {seconds:g}s"
                elif queued:
                    detail = f"no answer within {limit:g}s, queued for the retry job"
                else:
                    detail = f"not cancelled and not queued (ledger {ledger})"
                lines.append(
                    RouteLine(
                        route=name,
                        broker=broker_label(brokers[name]),
                        portfolio_id=pid,
                        client_id=client_id,
                        cancelled=cancelled,
                        seconds=seconds,
                        queued=queued,
                        silent=expect_silent,
                        ok=ok,
                        detail=detail,
                    )
                )
        _release(brokers)
    return RouteDrillReport(
        started_at=started,
        finished_at=SYSTEM_CLOCK.now(),
        limit_seconds=limit,
        engage_seconds=engage_seconds,
        routes=tuple(lines),
        halt_id=view.id,
    )


def live_soak_report(
    settings: Settings,
    *,
    portfolio_id: str,
    days: int = 20,
    end: date | None = None,
    model_portfolio_id: str | None = None,
) -> SoakReport:
    with AppContext(settings).state() as state:
        return soak_report(
            state,
            portfolio_id=portfolio_id,
            days=days,
            end=end,
            model_portfolio_id=model_portfolio_id,
        )


def reconcile_portfolio(
    settings: Settings,
    *,
    portfolio_id: str,
    brokers: Callable[[str], object | None] | None = None,
) -> StartupReconcile | None:
    """Reconcile one portfolio's open orders with its broker now, the way
    the submit job does before it sends (``startup_reconcile``). ``None``
    when the portfolio trades at no external broker. It only reads the
    broker, it never sends or cancels."""
    from stonks.execution.reconcile import startup_reconcile

    with AppContext(settings).state() as state:
        state.migrate()
        broker = brokers(portfolio_id) if brokers else open_api_broker(settings, portfolio_id)
        if broker is None:
            return None
        try:
            return startup_reconcile(broker, state, portfolio_id=portfolio_id)  # type: ignore[arg-type]
        finally:
            close_broker(broker)
