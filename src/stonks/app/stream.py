"""The live engine status for the console and the MCP server (roadmap 21.3.4).

The engine runs in its own process and writes its ``engine_status`` row
(:mod:`stonks.engine.status`). This service reads that row and adds what a
person needs to judge it: is the engine live, is its market open, is the
dead-man about to fire, how is the stream, how fast does it decide.

``intraday_pnl`` says whether intraday P&L rows are kept (roadmap 21.3.3,
``[production.intraday_pnl]``). The rows themselves are per portfolio and
come from ``GET /api/risk/intraday``, scoped to the caller's portfolios.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Collection, Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from stonks.accounts import Role
from stonks.app.context import AppContext
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.engine.deadman import CalendarFor, silence_of
from stonks.engine.monitor import LatencyHistogram
from stonks.engine.status import EngineStatus, EngineStatusStore
from stonks.logging import get_logger
from stonks.notify.store import redact_text
from stonks.scheduling.calendar import get_calendar
from stonks.streaming.health import StreamHealth, StreamProblem

_log = get_logger("stonks.app.stream")

DeadmanState = Literal["ok", "silent", "closed", "stopped"]

#: What one engine that has reported is doing (REQ-ADV-IMON-10).
#: ``stale``: its process holds the engine lock but stopped reporting.
#: ``crashed``: the process is gone without a clean stop.
EngineStage = Literal["starting", "live", "stale", "crashed", "closed", "stopped"]
#: The whole engine: one of those, or turned off, or on and not started.
EngineState = Literal["off", "not_started", "starting", "live", "stale", "crashed", "closed"]

#: Worst first: with several engines the one that needs a look decides.
_WORST: tuple[EngineStage, ...] = ("crashed", "stale", "starting", "live", "closed")

#: Stream error text can carry a vendor URL. Keys named here are scrubbed too.
_SECRET_ENV = ("EODHD_API_KEY",)


#: What everyone reads about a stream's last problem. The raw error goes to
#: admins only (``last_error_detail``).
PROBLEM_TEXT: dict[StreamProblem, str] = {
    "login": "The price feed refused our login. An admin has to check the feed's key or account.",
    "disconnect": "The price feed dropped the connection. The engine reconnects on its own.",
    "stale": "The price feed stopped sending prices. The engine reconnects on its own.",
    "bar_write": "Some minute prices could not be stored yet. The engine tries again.",
    "backfill": "A gap in the minute prices could not be filled from the data vendor.",
}
#: An error an older engine recorded without its kind.
PROBLEM_OTHER = "The price feed had a problem."


class LatencyView(BaseModel):
    count: int
    #: Upper estimates from the histogram buckets. ``null`` with no reading.
    p50_seconds: float | None
    p95_seconds: float | None
    mean_seconds: float | None
    max_seconds: float | None


class StreamHealthView(BaseModel):
    source: str
    #: idle, connecting, streaming, backoff, stopped or failed.
    state: str
    connected: bool
    connected_at: UtcDatetime | None
    last_event_at: UtcDatetime | None
    last_event_age_seconds: float | None
    connects: int
    disconnects: int
    bars_written: int
    late_ticks: int
    write_errors: int
    gaps: int
    backfills_ok: int
    backfills_failed: int
    #: The last problem in one plain sentence.
    last_error: str | None
    #: The raw error, keys scrubbed. Admins only, ``null`` for everyone else.
    last_error_detail: str | None = None
    #: Delayed quotes and bars received (an account without a market data
    #: subscription).
    delayed_events: int = 0
    #: The source sent delayed data and nothing live.
    delayed_only: bool = False
    #: Subscriptions in use as the vendor counts them (a ticker with trades
    #: and quotes counts twice, REQ-LEAD-LIVE-3), the configured cap and how
    #: many tickers were refused for it (REQ-ADV-STREAM-17).
    symbols: int = 0
    symbol_limit: int | None = None
    symbols_refused: int = 0
    #: The subscribed tickers, for admins only: the list can reveal other
    #: users' holdings (REQ-ADV-STREAM-21). ``null`` for everyone else.
    tickers: list[str] | None = None
    #: Ticks dropped for a timestamp too far ahead of the clock.
    future_ticks: int = 0
    #: Streamed bars the quality checks sent to quarantine.
    bars_quarantined: int = 0
    #: The recorder: ``off``, ``on`` or ``stopped`` (a full disk).
    recording: str = "off"
    #: Gaps no backfill has filled so far.
    gaps_open: int = 0
    #: Feeds of the source (``us``, ``crypto``) that send nothing while their
    #: market is open. Empty once the engine stops.
    silent_feeds: list[str] = []


class EngineView(BaseModel):
    engine_id: str
    calendar: str
    state: str
    #: Running and reporting within ``stale_after_seconds``. Not whether it
    #: trades real money: that is ``real_money``.
    live: bool
    #: ``starting``, ``live``, ``stale``, ``crashed``, ``closed`` (it waits
    #: for the open) or ``stopped``.
    stage: EngineStage
    #: One of its books trades real money at a broker.
    real_money: bool
    started_at: UtcDatetime
    updated_at: UtcDatetime
    stopped_at: UtcDatetime | None
    last_dispatch_at: UtcDatetime | None
    last_dispatch_age_seconds: float | None
    market_open: bool
    #: ``silent``: no bar close for ``deadman_minutes`` in market hours.
    deadman: DeadmanState
    silent_seconds: float | None
    bar_closes: int
    bars: int
    late_bars: int
    pending_closes: int
    handler_errors: dict[str, int]
    stream: StreamHealthView | None
    dispatch_lag: LatencyView
    event_to_order: LatencyView
    #: Wall time of every book's decision step on one bar close
    #: (REQ-ADV-ENGINE-13).
    decision_step: LatencyView | None = None
    #: The budget for that step in seconds, and how often it was broken.
    decision_budget_seconds: float | None = None
    decision_budget_breaches: int = 0
    #: Bars come from delayed quotes (paper books only, ADV5): label the
    #: engine's results "Delayed data".
    delayed_data: bool = False


class IntradayPnlView(BaseModel):
    #: ``[production.intraday_pnl] enabled`` and the snapshot table exists.
    available: bool
    #: Minutes between stored rows per book.
    snapshot_minutes: int
    note: str


class StreamStatusView(BaseModel):
    as_of: UtcDatetime
    #: ``[engine] enabled``, and how many books it has.
    engine_enabled: bool
    engine_books: int
    #: ``off``, ``not_started``, ``starting``, ``live``, ``stale``,
    #: ``crashed`` or ``closed``, with one plain sentence on what it means
    #: and what to do.
    engine_state: EngineState
    engine_note: str
    #: Why the engine would refuse its books, else null.
    engine_problem: str | None = None
    streaming_enabled: bool
    streaming_note: str
    source: str
    deadman_minutes: int
    stale_after_seconds: float
    engines: list[EngineView]
    intraday_pnl: IntradayPnlView
    #: The stream running inside the app (``[streaming] run_in_app``),
    #: ``null`` when there is none.
    app_stream: StreamHealthView | None = None


INTRADAY_PNL_ON = (
    "Intraday P&L per portfolio from the engine's live marks, stored every {minutes} minutes. "
    "Daily P&L stays on the portfolio pages."
)
INTRADAY_PNL_OFF = (
    "Intraday P&L is not kept on this server, so there is nothing to show here. "
    "Daily P&L stays on the portfolio pages."
)


STREAMING_OFF = (
    "Real-time prices are turned off, so prices come from the daily and intraday ingest. An admin "
    "turns them on with Real-time prices on in System settings."
)
STREAMING_ON = "Real-time prices are turned on."
#: What the app's real-time prices do now (``StreamHostService.state``).
LIVE_PRICES_NOTES: dict[str, str] = {
    "live": (
        "Real-time prices come in for what the holder of the data key trades, holds and watches."
    ),
    "no_symbols": (
        "Real-time prices are on and start with the first order, holding, price alert or watchlist."
    ),
    "no_key": "This install has no key for real-time prices, so prices are end of day.",
    "not_included": "The data plan of this install has no real-time prices, so prices are end of day.",
    "failed": "The real-time prices failed and start again by themselves. Daily prices still work.",
}

ENGINE_OFF = (
    "Intraday trading is turned off for this install, so nothing trades during the day. "
    "The daily trading run does not need it. An admin turns it on with Intraday trading on in "
    "System settings."
)
_NOTES: dict[str, str] = {
    "off": ENGINE_OFF,
    "not_started": "The engine is on and not running. It starts 15 minutes before the open.",
    "starting": "The engine is starting. It decides on the first minute that closes.",
    "live": "Minutes close on time and decisions go out.",
    "stale": (
        "The engine stopped reporting but its process is still there. New entries wait until it "
        "reports again. If it stays like this, stop it and start it again."
    ),
    "crashed": (
        "The engine ended without a clean stop. Nothing new is sent. The next start settles its "
        "open orders with the broker and carries on from the last finished minute."
    ),
    "closed": "The market is closed. The engine waits for the open.",
    "stopped": "The engine was stopped. It makes no decisions until it starts again.",
}


def engine_note(state: str, *, books: int, problem: str | None = None) -> str:
    """One plain line on ``state``: what it means and what to do next."""
    if state == "not_started":
        if problem:
            return f"The engine will not start. {problem}"
        if books == 0:
            return (
                "No portfolio trades during the day. Set one up on the page of a paper portfolio."
            )
    return _NOTES[state]


def engine_stage(
    status: EngineStatus,
    now: datetime,
    *,
    stale_after: timedelta,
    market_open: bool,
    process_up: Callable[[], bool],
    last_run: str | None = None,
) -> EngineStage:
    """What the engine behind ``status`` is doing. ``process_up`` says
    whether the engine lock is held. It is asked only for an engine that
    stopped reporting. ``last_run``: the latest run row's status, which
    tells a failed run from a clean stop."""
    if status.stopped_at is not None:
        return "crashed" if last_run in ("failed", "crashed") else "stopped"
    if not status.is_live(now, stale_after=stale_after):
        return "stale" if process_up() else "crashed"
    stream = status.stream
    connected = stream is None or stream.state == "streaming"
    if status.last_dispatch_at is None and (not connected or market_open):
        return "starting"
    return "live" if market_open else "closed"


def overall_stage(enabled: bool, stages: Sequence[EngineStage | str]) -> EngineState:
    """The whole engine in one state. Turned off wins over an engine that
    ended, never over one whose process still runs."""
    running = [s for s in stages if s not in ("stopped", "crashed")]
    if not enabled and not running:
        return "off"
    for stage in _WORST:
        if stage in stages and stage != "stopped":
            return stage
    return "not_started"


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 6)


def latency_view(h: LatencyHistogram) -> LatencyView:
    n = h.count
    return LatencyView(
        count=n,
        p50_seconds=_round(h.quantile(0.5)),
        p95_seconds=_round(h.quantile(0.95)),
        mean_seconds=_round(h.total / n) if n else None,
        max_seconds=_round(h.max) if n else None,
    )


def _secrets() -> list[str]:
    return [v for v in (os.environ.get(k) for k in _SECRET_ENV) if v]


def _stream_view(
    status: EngineStatus, now: datetime, live: bool, *, admin: bool
) -> StreamHealthView | None:
    h = status.stream
    if h is None:
        return None
    return stream_health_view(h, now, live, admin=admin)


def stream_health_view(
    h: StreamHealth, now: datetime, live: bool, *, admin: bool
) -> StreamHealthView:
    """``h`` for the console. ``admin`` decides whether the ticker list shows."""
    age = (now - h.last_event_at).total_seconds() if h.last_event_at else None
    return StreamHealthView(
        source=h.source,
        state=h.state if live else "stopped",
        connected=live and h.state == "streaming",
        connected_at=h.connected_at,
        last_event_at=h.last_event_at,
        last_event_age_seconds=_round(max(age, 0.0)) if age is not None else None,
        connects=h.connects,
        disconnects=h.disconnects,
        bars_written=h.bars_written,
        late_ticks=h.late_ticks,
        write_errors=h.write_errors,
        gaps=sum(h.gaps_total.values()),
        backfills_ok=h.backfills_ok,
        backfills_failed=h.backfills_failed,
        last_error=_plain_problem(h.last_problem) if h.last_error else None,
        last_error_detail=(
            redact_text(h.last_error, _secrets()) if admin and h.last_error else None
        ),
        delayed_events=h.delayed_events,
        delayed_only=h.delayed_only,
        symbols=h.symbols or len(h.tickers),
        symbol_limit=h.symbol_limit,
        symbols_refused=len(h.symbols_refused),
        tickers=list(h.tickers) if admin else None,
        future_ticks=h.future_ticks,
        bars_quarantined=h.bars_quarantined,
        recording=h.recording,
        gaps_open=h.gaps_open,
        silent_feeds=list(h.silent_feeds) if live else [],
    )


def _plain_problem(problem: StreamProblem | None) -> str:
    return PROBLEM_OTHER if problem is None else PROBLEM_TEXT[problem]


def _market_open(status: EngineStatus, now: datetime, calendar_for: CalendarFor) -> bool:
    try:
        return calendar_for(status.calendar).is_open_at(now)
    except Exception:  # an unknown calendar reads as closed
        return False


def engine_view(
    status: EngineStatus,
    now: datetime,
    *,
    deadman_minutes: int,
    stale_after: timedelta,
    calendar_for: CalendarFor = get_calendar,
    fallback_calendar: str = "XNYS",
    admin: bool = False,
    process_up: Callable[[], bool] = lambda: False,
    last_run: str | None = None,
    real_money: Collection[str] = (),
) -> EngineView:
    """One engine's row for a person. ``admin`` adds the raw stream error."""
    live = status.is_live(now, stale_after=stale_after)
    market_open = _market_open(status, now, calendar_for)
    silence = silence_of(
        status,
        now,
        minutes=deadman_minutes,
        calendar_for=calendar_for,
        fallback_calendar=fallback_calendar,
    )
    deadman: DeadmanState
    if status.stopped_at is not None:
        deadman = "stopped"
    elif silence is not None:
        deadman = "silent"
    elif not market_open:
        deadman = "closed"
    else:
        deadman = "ok"
    driver = status.driver
    last = status.last_dispatch_at
    return EngineView(
        engine_id=status.engine_id,
        calendar=status.calendar,
        state=status.state if live or status.stopped_at else "no heartbeat",
        live=live,
        stage=engine_stage(
            status,
            now,
            stale_after=stale_after,
            market_open=market_open,
            process_up=process_up,
            last_run=last_run,
        ),
        real_money=any(pid in real_money for pid in broker_portfolios(status)),
        started_at=status.started_at,
        updated_at=status.updated_at,
        stopped_at=status.stopped_at,
        last_dispatch_at=last,
        last_dispatch_age_seconds=_round(max((now - last).total_seconds(), 0.0)) if last else None,
        market_open=market_open,
        deadman=deadman,
        silent_seconds=_round(silence.silent_seconds) if silence else None,
        bar_closes=int(driver.get("bar_closes") or 0),
        bars=int(driver.get("bars") or 0),
        late_bars=int(driver.get("late_bars") or 0),
        pending_closes=int(driver.get("pending_closes") or 0),
        handler_errors={
            k: v for k, v in status.handler_errors().items() if not k.startswith("monitor.")
        },
        stream=_stream_view(status, now, live, admin=admin),
        dispatch_lag=latency_view(status.latency("dispatch_lag")),
        event_to_order=latency_view(status.latency("event_to_order")),
        decision_step=latency_view(status.latency("decision_step")),
        decision_budget_seconds=status.decision_budget()[0],
        decision_budget_breaches=status.decision_budget()[1],
        delayed_data=bool(status.snapshot.get("delayed_data")),
    )


def broker_portfolios(status: EngineStatus) -> list[str]:
    """The portfolios ``status``'s engine trades at a broker."""
    books = status.snapshot.get("books")
    return [
        str(b.get("portfolio_id"))
        for b in (books if isinstance(books, list) else [])
        if isinstance(b, dict) and not b.get("simulated", True)
    ]


class StreamService:
    def __init__(
        self,
        ctx: AppContext,
        *,
        clock: Callable[[], datetime] | None = None,
        calendar_for: CalendarFor = get_calendar,
        hosted: Callable[[], tuple[StreamHealth | None, bool]] | None = None,
        live_prices: Callable[[], str] | None = None,
    ) -> None:
        self._ctx = ctx
        self._clock = clock or (lambda: datetime.now(UTC))
        self._calendar_for = calendar_for
        #: The in-app stream's health and whether it runs (``StreamHostService``).
        self._hosted = hosted
        #: What the app's real-time prices do now (``StreamHostService.state``).
        self._live_prices = live_prices

    def status(self, principal: Principal) -> StreamStatusView:
        require(principal, Permission.READ)
        engine = self._ctx.settings.engine
        settings = self._ctx.settings.streaming
        monitor = settings.monitor
        stale = timedelta(seconds=monitor.stale_after_seconds)
        now = self._clock()
        admin = principal.role == Role.ADMIN
        rows = EngineStatusStore(self._ctx.settings.state.path).read_all()
        last_run, real_money, problem = self._engine_facts(rows)
        engines = [
            engine_view(
                s,
                now,
                deadman_minutes=monitor.deadman_minutes,
                stale_after=stale,
                calendar_for=self._calendar_for,
                fallback_calendar=settings.calendar,
                admin=admin,
                process_up=self._process_up,
                last_run=last_run,
                real_money=real_money,
            )
            for s in rows
        ]
        state = overall_stage(engine.enabled, [e.stage for e in engines])
        if problem and not principal.scope.is_service and principal.role != Role.ADMIN:
            # it names a book and what its account holds
            problem = "An admin has to fix its setup first."
        return StreamStatusView(
            as_of=now,
            engine_enabled=engine.enabled,
            engine_books=len(engine.books),
            engine_state=state,
            engine_note=engine_note(state, books=len(engine.books), problem=problem),
            engine_problem=problem,
            streaming_enabled=settings.enabled,
            streaming_note=self._streaming_note(settings.enabled),
            source=settings.source,
            deadman_minutes=monitor.deadman_minutes,
            stale_after_seconds=monitor.stale_after_seconds,
            engines=engines,
            intraday_pnl=self._pnl_view(),
            app_stream=self._app_stream(now, admin),
        )

    def _streaming_note(self, enabled: bool) -> str:
        if not enabled:
            return STREAMING_OFF
        state = self._live_prices() if self._live_prices is not None else ""
        return LIVE_PRICES_NOTES.get(state, STREAMING_ON)

    def _app_stream(self, now: datetime, admin: bool) -> StreamHealthView | None:
        if self._hosted is None:
            return None
        health, running = self._hosted()
        if health is None:
            return None
        return stream_health_view(health, now, running, admin=admin)

    def _engine_facts(
        self, rows: Sequence[EngineStatus]
    ) -> tuple[str | None, set[str], str | None]:
        """The latest live run's status, the engine portfolios that trade
        real money, and why the books would be refused."""
        from stonks.engine.book_checks import config_problem, real_money_portfolios
        from stonks.engine.recovery import EngineRuns

        with self._ctx.state() as state:
            run = EngineRuns(state).latest()
            pids = {pid for s in rows for pid in broker_portfolios(s)}
            return (
                run.status if run is not None else None,
                set(real_money_portfolios(state, pids)),
                config_problem(self._ctx.settings, state),
            )

    def _process_up(self) -> bool:
        from stonks.engine.control import EngineControl
        from stonks.engine.settings import control_dir_for

        settings = self._ctx.settings
        try:
            return EngineControl(control_dir_for(settings.engine, settings.state.path)).running()
        except OSError as exc:  # an unreadable control folder never breaks the page
            _log.warning("stream.engine_lock_unreadable", error=str(exc))
            return False

    def _pnl_view(self) -> IntradayPnlView:
        from stonks.production.intraday_pnl import intraday_snapshots_enabled

        cfg = self._ctx.settings.production.intraday_pnl
        with self._ctx.state() as state:
            available = cfg.enabled and intraday_snapshots_enabled(state)
        note = (
            INTRADAY_PNL_ON.format(minutes=cfg.snapshot_minutes) if available else INTRADAY_PNL_OFF
        )
        return IntradayPnlView(
            available=available, snapshot_minutes=cfg.snapshot_minutes, note=note
        )
