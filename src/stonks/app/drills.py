"""Operator drills and the soak report (roadmap 19.11) for the CLI.

- :func:`run_kill_switch_drill_scratch` runs the kill switch drill on a
  fresh scratch state DB in a temporary folder, through the real
  ``HaltService.engage_kill`` (global scope, stop-all), with the simulated
  working-order broker unless a test passes another. No real order is ever
  sent. Afterwards one row goes into ``kill_switch_drills`` in the real
  state DB (unless ``record=False``), which the live stage gates read.
  Nothing else in production is read or written.
- :func:`live_soak_report` reads the paper soak report of one portfolio
  from the configured state DB (read-only).
- :func:`reconcile_portfolio` syncs one portfolio's open orders with its
  broker now (the runbooks' manual reconcile).
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from stonks.accounts import Scope
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.context import AppContext
from stonks.config import BrokersConfig, Settings, StateConfig
from stonks.execution.brokers.base import close_broker
from stonks.execution.reconcile import StartupReconcile
from stonks.production.drills import (
    DRILL_ACTOR,
    DRILL_REASON,
    CancelSendP95,
    DrillReport,
    SimulatedWorkingBroker,
    cancel_send_p95,
    record_drill,
    run_kill_switch_drill,
)
from stonks.production.portfolio_broker import open_api_broker, open_portfolio_broker
from stonks.production.soak import SoakReport, soak_report
from stonks.store.state import SqliteState

__all__ = [
    "cancel_send_figure",
    "live_soak_report",
    "reconcile_portfolio",
    "run_kill_switch_drill_scratch",
]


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
