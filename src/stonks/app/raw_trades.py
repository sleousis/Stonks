"""RawTradeService: the store of raw trades and quotes for the console, the
API and the CLI (REQ-LEAD-TICK-1, -2, -3).

An admin sees what the store holds against its limits, asks what fetching
past trades takes (days, calls, size, time) and starts the fetch as a job.
Bars of seconds are for charts: anyone signed in may read them for a day that
is over. Today's come from the price stream, so they are live prices of the data
vendor: only the holder of the data key reads them, and everyone once the
vendor agreed in writing (:mod:`stonks.streaming.access`, REQ-LEAD-LIVE-9).
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import AppError, ConflictError, ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.serialize import UtcDatetime, as_utc
from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.timeutil import day_start
from stonks.logging import get_logger
from stonks.raw_trades.bars import SECOND_STEPS, bars_from_trades
from stonks.raw_trades.history import (
    FetchPlan,
    HistoryRangeError,
    fetch_history,
    plan_fetch,
)
from stonks.raw_trades.settings import MAX_TICKERS, RawTradeSettings
from stonks.raw_trades.store import RawTradeStore, StoredDay
from stonks.store.lake import LakeLocked

_log = get_logger("stonks.app.raw_trades")

RAW_TRADES_JOB = "raw_trades_fetch"

#: Most bars of seconds in one answer: an hour of 1 second bars.
MAX_SECOND_BARS = 3_600
#: Longest range one fetch may ask for, in calendar days.
MAX_RANGE_DAYS = 370
#: Days listed ticker by ticker. Counting reads their files.
SHOWN_DAYS = 30

KeepState = Literal["off", "waiting", "keeping", "size_limit", "disk"]


class StoredDayView(BaseModel):
    day: date
    ticker: str
    trades: int
    quotes: int
    fetched: bool = Field(description="True when the whole day came from the data vendor.")


class RawTradesView(BaseModel):
    """What the store holds, and whether the price stream feeds it."""

    keep: bool
    tickers: list[str]
    max_tickers: int = MAX_TICKERS
    max_days: int
    max_gb: float
    state: KeepState = Field(
        description="off: switched off. waiting: on, and the price stream has not sent anything "
        "yet. keeping: on. size_limit and disk: stopped for today."
    )
    state_at: UtcDatetime | None = None
    not_streamed: list[str] = Field(
        default_factory=list,
        description="Chosen tickers the price stream does not follow, so nothing is kept for them.",
    )
    stream_on: bool
    days: int
    bytes: int
    oldest: date | None
    newest: date | None
    contents: list[StoredDayView] = Field(
        description=f"Tickers of the newest {SHOWN_DAYS} days, newest day first."
    )


class RawTradesRange(BaseModel):
    """Which past trades to fetch."""

    ticker: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9._\-]+$")
    start: date
    end: date


class RawTradesPlanView(BaseModel):
    """What fetching a range takes. Trades, size and time are estimates from
    the stored daily volume."""

    ticker: str
    start: date
    end: date
    days: int
    held: int = Field(description="Trading days of the range that are fetched already.")
    calls: int = Field(description="Calls of the data plan this uses.")
    trades: int
    bytes: int
    seconds: float
    days_without_volume: int = Field(
        description="Days with no stored volume. Their size is only a rough guess."
    )
    free_bytes: int
    free_days: int
    refused: str | None = Field(
        default=None, description="Why this range cannot be fetched, in plain words."
    )
    refused_by: Literal["days", "size"] | None = Field(
        default=None, description="Which limit of the store refuses it."
    )


class RawTradesResult(BaseModel):
    """What a finished fetch stored."""

    ticker: str
    days: int
    trades: int
    empty: list[date]
    failed: list[date]
    seconds: float
    stopped: str | None = Field(
        default=None, description="Why it ended early, in plain words. The days it has are kept."
    )


class SecondBar(BaseModel):
    timestamp: UtcDatetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    trades: int


class SecondBarsView(BaseModel):
    ticker: str
    seconds: int
    bars: list[SecondBar]
    truncated: bool = Field(description="True when more bars follow the last one shown.")


class RawTradeService:
    def __init__(
        self,
        context: AppContext,
        runner: JobRunner | None = None,
        *,
        clock: Clock = SYSTEM_CLOCK,
        sees_stream: Callable[[Principal], bool] = lambda _principal: False,
        following: Callable[[], Collection[str]] = tuple,
    ) -> None:
        """``sees_stream``: who may read what the live stream wrote today
        (``LivePricesService.sees_stream``). Nobody without it. ``following``:
        the tickers the app's stream follows now, picked from holdings,
        watchlists and open pages (``StreamHostService.following``)."""
        self._ctx = context
        self._runner = runner
        self._clock = clock
        self._sees_stream = sees_stream
        self._following = following
        #: A stored day's counts, until one of its files changes.
        self._counted: dict[date, tuple[object, list[StoredDay]]] = {}
        if runner is not None:
            # a day already fetched is skipped, so running it again goes on
            runner.register(
                RAW_TRADES_JOB,
                self._handle,
                lock="raw_trades",
                cancellable=True,
                operation=True,
                restart="rerun",
            )

    @property
    def _settings(self) -> RawTradeSettings:
        return self._ctx.settings.raw_trades

    def _store(self) -> RawTradeStore:
        return RawTradeStore(self._settings.dir)

    # ---- what is there ----------------------------------------------------------

    def view(self, principal: Principal) -> RawTradesView:
        require(principal, Permission.OPERATIONS_RUN)
        cfg, stream = self._settings, self._ctx.settings.streaming
        store = self._store()
        usage = store.usage()
        status = store.read_status() or {}
        followed = {t.upper() for t in (*stream.tickers, *self._following())}
        return RawTradesView(
            keep=cfg.keep,
            tickers=cfg.tickers,
            max_days=cfg.max_days,
            max_gb=cfg.max_gb,
            state=self._state(status),
            state_at=_stamp(status.get("at")),
            not_streamed=[t for t in cfg.tickers if t not in followed] if cfg.keep else [],
            stream_on=stream.enabled,
            days=usage.days,
            bytes=usage.bytes,
            oldest=usage.oldest,
            newest=usage.newest,
            contents=[
                StoredDayView(
                    day=d.day, ticker=d.ticker, trades=d.trades, quotes=d.quotes, fetched=d.fetched
                )
                for d in self._contents(store)
            ],
        )

    def _contents(self, store: RawTradeStore) -> list[StoredDay]:
        out: list[StoredDay] = []
        for day in reversed(store.days()[-SHOWN_DAYS:]):
            try:
                stamp = store.day_stamp(day)
                known = self._counted.get(day)
                if known is None or known[0] != stamp:
                    known = (stamp, store.day_contents(day))
                    self._counted[day] = known
                out.extend(known[1])
            except Exception as exc:  # a day pruned or half written while we look
                _log.warning("raw_trades.day_unreadable", day=day.isoformat(), error=str(exc))
        return out

    def _state(self, status: dict[str, Any]) -> KeepState:
        """The keeper writes its state to the store, because it may run in
        another process. A word from an earlier day no longer counts."""
        if not self._settings.keep or not self._settings.tickers:
            return "off"
        state, at = status.get("state"), _stamp(status.get("at"))
        today = self._clock.now().date()
        if state in ("size_limit", "disk"):
            return state if at is not None and at.date() == today else "waiting"
        return (
            "keeping" if state == "keeping" and self._ctx.settings.streaming.enabled else "waiting"
        )

    # ---- past trades --------------------------------------------------------------

    def plan(self, principal: Principal, asked: RawTradesRange) -> RawTradesPlanView:
        """What fetching ``asked`` takes. Asks the vendor for nothing."""
        require(principal, Permission.OPERATIONS_RUN)
        plan = self._plan(asked)
        return RawTradesPlanView(
            ticker=plan.ticker,
            start=asked.start,
            end=asked.end,
            days=len(plan.sessions),
            held=plan.held,
            calls=plan.calls,
            trades=plan.trades,
            bytes=plan.bytes,
            seconds=round(plan.seconds, 1),
            days_without_volume=plan.days_without_volume,
            free_bytes=plan.free_bytes,
            free_days=plan.free_days,
            refused=plan.refused,
            refused_by=plan.refused_by,
        )

    def fetch(self, principal: Principal, asked: RawTradesRange) -> Job:
        """Fetch ``asked`` in the background."""
        require(principal, Permission.OPERATIONS_RUN)
        if self._runner is None:
            raise ConflictError("jobs do not run here")
        plan = self._plan(asked)
        if plan.refused is not None:
            raise ValidationError(plan.refused)
        if not plan.sessions:
            raise ValidationError("Every day of this range is already here.")
        params = asked.model_dump(mode="json") | {"ticker": plan.ticker}
        job = self._runner.submit(RAW_TRADES_JOB, params, owner_id=principal.user_id)
        self._audit(principal, job.id, params, plan)
        return job

    def run(self, asked: RawTradesRange, ctx: JobContext | None = None) -> RawTradesResult:
        """The fetch itself. Fails with the reason when nothing came back."""
        plan = self._plan(asked)
        total = len(plan.sessions)
        done = 0

        def on_day(_: date) -> None:
            nonlocal done
            done += 1
            if ctx is not None:
                ctx.progress(done / max(total, 1), f"{done} of {total} days")

        source = self._ctx.build_source(self._settings.history_source)
        try:
            result = fetch_history(
                plan,
                source,
                self._store(),
                self._settings,
                checkpoint=ctx.check_cancelled if ctx is not None else lambda: None,
                on_day=on_day,
            )
        except HistoryRangeError as exc:
            raise ValidationError(str(exc)) from exc
        if result.stopped is not None and not result.days:
            raise AppError(result.stopped)
        return RawTradesResult(
            ticker=result.ticker,
            days=len(result.days),
            trades=result.trades,
            empty=result.empty,
            failed=result.failed,
            seconds=round(result.seconds, 1),
            stopped=result.stopped,
        )

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> RawTradesResult:
        return self.run(RawTradesRange.model_validate(params), ctx)

    def _plan(self, asked: RawTradesRange) -> FetchPlan:
        from stonks.scheduling.calendar import (
            CalendarRangeError,
            UnknownCalendarError,
            calendar_for_ticker,
        )

        ticker = asked.ticker.strip().upper()
        if asked.end < asked.start:
            raise ValidationError("The last day is before the first day.")
        if (asked.end - asked.start).days >= MAX_RANGE_DAYS:
            raise ValidationError("Choose a range of at most a year.")
        source = self._ctx.build_source(self._settings.history_source)
        if not source.serves_trades(ticker):
            raise ValidationError(
                f"The data vendor has past trades of US listings only, not of {ticker}."
            )
        try:
            sessions = calendar_for_ticker(ticker).sessions(asked.start, asked.end)
        except (UnknownCalendarError, CalendarRangeError) as exc:
            raise ValidationError(f"No trading calendar covers {ticker} in this range.") from exc
        try:
            return plan_fetch(
                ticker,
                sessions,
                self._volumes(ticker, asked),
                self._store(),
                self._settings,
                today=self._clock.now().date(),
            )
        except HistoryRangeError as exc:
            raise ValidationError(str(exc)) from exc

    def _volumes(self, ticker: str, asked: RawTradesRange) -> dict[date, float]:
        """The stored daily volumes. None from a shell beside the running app,
        which holds the lake: the size is then a rough guess, and says so."""
        try:
            with self._ctx.lake() as lake:
                prices = lake.get_prices(ticker, asked.start, asked.end)
        except LakeLocked:
            _log.info("raw_trades.plan_without_volumes", ticker=ticker)
            return {}
        rows: Any = prices.itertuples(index=False)
        return {
            row.date: float(row.volume)
            for row in rows
            if row.volume is not None and row.volume == row.volume
        }

    def _audit(
        self, principal: Principal, job_id: str, params: dict[str, Any], plan: FetchPlan
    ) -> None:
        from stonks.accounts.audit import AuditLog

        try:
            with self._ctx.state() as state:
                AuditLog(state).record(
                    principal.actor,
                    "raw_trades.fetch",
                    "job",
                    job_id,
                    details={**params, "calls": plan.calls, "days": len(plan.sessions)},
                )
        except Exception as exc:
            _log.error("raw_trades.audit_failed", job_id=job_id, error=str(exc))

    # ---- charts -------------------------------------------------------------------

    def bars(
        self,
        principal: Principal,
        ticker: str,
        *,
        day: date,
        seconds: int,
        after: datetime | None = None,
    ) -> SecondBarsView:
        """Bars of ``seconds`` built from the stored trades of ``day``, from
        its first trade or ``after``, at most :data:`MAX_SECOND_BARS`."""
        require(principal, Permission.READ)
        if seconds not in SECOND_STEPS:
            steps = ", ".join(str(s) for s in SECOND_STEPS[:-1])
            raise ValidationError(f"Choose bars of {steps} or {SECOND_STEPS[-1]} seconds.")
        if day >= self._clock.now().date() and not self._sees_stream(principal):
            raise PermissionDenied(
                "Today's trades are real-time prices, and those of this install are for the"
                " holder of its data key only. Choose a day that is over."
            )
        start, end = day_start(day), day_start(day + timedelta(days=1))
        if after is not None:
            start = max(start, as_utc(after).astimezone(UTC).replace(tzinfo=None))
        trades = self._store().trades(ticker.strip().upper(), start, end)
        bars = bars_from_trades(trades, seconds)
        shown = bars.head(MAX_SECOND_BARS)
        rows: Any = shown.itertuples(index=False)
        return SecondBarsView(
            ticker=ticker.strip().upper(),
            seconds=seconds,
            bars=[
                SecondBar(
                    timestamp=row.timestamp.to_pydatetime(),
                    open=row.open,
                    high=row.high,
                    low=row.low,
                    close=row.close,
                    volume=row.volume,
                    trades=int(row.trades),
                )
                for row in rows
            ],
            truncated=len(bars) > len(shown),
        )


def _stamp(raw: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        return None
