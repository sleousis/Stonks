"""What is degraded right now (P49), for the health report.

The app keeps serving while a part of it is slow or down: the backfill
status serves its last counts, a slow state query is only logged, the
assistant says its model is unreachable when asked. This module lists each
such block with a plain sentence so the health page shows it, and the
health answer stays 200 with ``degraded`` set instead of failing.

Every check is bounded: the lake, backfill and slow query checks read memory
only, the lab, notification and stream reads and the assistant ping wait at most
``CHECK_WAIT_SECONDS`` and are then served from their last result. A check
that fails is itself listed, never raised.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

import anyio
from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.jobs import StalledJob
from stonks.app.last_known import LastKnown, Reading
from stonks.assistant.model import ChatModel, ModelError
from stonks.assistant.settings import AssistantConfig
from stonks.config import Settings
from stonks.logging import get_logger
from stonks.store import state as state_store

_log = get_logger("stonks.app.degraded")

DegradedBlock = Literal[
    "lake",
    "backfill",
    "backfill_status",
    "state_queries",
    "assistant_model",
    "lab",
    "lab_job",
    "notifications",
    "streaming",
]

#: Job kinds that count as lab jobs for the "stuck without progress" check.
LAB_JOB_KINDS: frozenset[str] = frozenset(
    {
        "backtest",
        "lab_run",
        "lab_ensure",
        "lab_sweep",
        "lab_verify",
        "ideas_recheck",
        "studio_backtest",
        "studio_lab_run",
        "studio_lockbox",
        "signal_ic",
        "factor_bench",
        "factor_tearsheet",
        "factor_rank_test",
        "ranking_model_train",
        "options_backtest",
        "model_retrain",
        "assistant_research",
    }
)
#: Longest wait of one check that reads the store or the network.
CHECK_WAIT_SECONDS = 2.0
#: How long a ping result of the assistant model is reused.
ASSISTANT_PING_EVERY_SECONDS = 60.0

#: This many lab jobs in a row that crashed within ``LAB_CRASH_WINDOW``
#: mean the lab is broken, not one strategy.
LAB_CRASHES = 3
LAB_CRASH_WINDOW = timedelta(hours=24)

#: Delivery channels by the name people read.
_CHANNEL_WORDS = {
    "webpush": "Web push",
    "telegram": "Telegram",
    "email": "Email",
    "webhook": "Webhook",
}

_KIND_WORDS = {"lab_run": "lab run", "lab_sweep": "lab sweep", "lab_verify": "lab verify"}


class DegradedBlockView(BaseModel):
    block: DegradedBlock = Field(description="Which part of the app is degraded.")
    message: str = Field(description="A plain sentence: what is wrong and what it means.")
    #: How old the value served instead is, or how long the problem has
    #: lasted (``None``: not known).
    age_seconds: float | None = None
    #: The job id, for ``lab_job``.
    subject: str | None = None


class _BackfillStatus(Protocol):
    def status_reading(self) -> Reading[Any]: ...

    def failure(self) -> str | None: ...


class _StalledJobs(Protocol):
    def stalled(self, kinds: Iterable[str], *, since: datetime) -> list[StalledJob]: ...

    def crash_streak(self, kinds: Iterable[str], *, since: datetime) -> int: ...


class _Assistant(Protocol):
    @property
    def config(self) -> AssistantConfig: ...

    model_factory: Callable[[AssistantConfig], ChatModel]


class DegradedService:
    def __init__(
        self,
        context: AppContext,
        *,
        jobs: _StalledJobs,
        backfill: _BackfillStatus,
        assistant: _Assistant,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._jobs = jobs
        self._backfill = backfill
        self._assistant = assistant
        self._clock = clock or (lambda: datetime.now(UTC))
        self._stalled: LastKnown[list[StalledJob]] = LastKnown(
            "degraded-lab-jobs", wait_seconds=CHECK_WAIT_SECONDS
        )
        self._crashes: LastKnown[int] = LastKnown(
            "degraded-lab-crashes", wait_seconds=CHECK_WAIT_SECONDS
        )
        self._deliveries: LastKnown[list[tuple[str, str]]] = LastKnown(
            "degraded-deliveries", wait_seconds=CHECK_WAIT_SECONDS
        )
        self._streams: LastKnown[list[tuple[str, str]]] = LastKnown(
            "degraded-streams", wait_seconds=CHECK_WAIT_SECONDS
        )
        self._ping: LastKnown[str | None] = LastKnown(
            "degraded-assistant-ping", wait_seconds=CHECK_WAIT_SECONDS
        )
        #: The effective settings of the last fresh check: the cached-only
        #: answer must not re-read the console overrides from the state file.
        self._seen: Settings | None = None

    def blocks(self, *, fresh: bool = True) -> list[DegradedBlockView]:
        """Each degraded block now, in a fixed order. Never raises. With
        ``fresh=False`` nothing is read or pinged: the last results only,
        for the public liveness probe, which must answer at once."""
        out: list[DegradedBlockView] = []
        try:
            if fresh or self._seen is None:
                self._seen = self._ctx.settings if fresh else self._ctx.base_settings
        except Exception as exc:  # the overrides could not be read: keep the last ones
            _log.warning("degraded.settings_failed", error=str(exc))
            if self._seen is None:
                self._seen = self._ctx.base_settings
        checks: tuple[Callable[[bool], list[DegradedBlockView]], ...] = (
            self._lake,
            self._backfill_run,
            self._backfill_status,
            self._state_queries,
            self._assistant_model,
            self._lab,
            self._lab_jobs,
            self._notifications,
            self._streaming,
        )
        for check in checks:
            try:
                out.extend(check(fresh))
            except Exception as exc:  # a broken check never breaks the health answer
                _log.warning("degraded.check_failed", check=check.__name__, error=str(exc))
        return out

    def _settings(self) -> Settings:
        assert self._seen is not None  # set by blocks()
        return self._seen

    # ---- checks --------------------------------------------------------------------

    def _backfill_run(self, fresh: bool) -> list[DegradedBlockView]:
        error = self._backfill.failure()
        if error is None:
            return []
        return [
            DegradedBlockView(
                block="backfill",
                message=f"The backfill stopped. {error.rstrip('.')}. What it stored is kept.",
            )
        ]

    def _lab(self, fresh: bool) -> list[DegradedBlockView]:
        since = self._clock() - LAB_CRASH_WINDOW
        reading = self._known(
            self._crashes, lambda: self._jobs.crash_streak(LAB_JOB_KINDS, since=since), fresh
        )
        if reading.value is None and reading.error is not None:
            return [_unchecked("lab", "The lab", reading.error)]
        if (reading.value or 0) < LAB_CRASHES:
            return []
        return [
            DegradedBlockView(
                block="lab",
                message=(
                    f"The last {reading.value} lab jobs crashed. Backtests and lab runs may "
                    "not work. Trading is not affected."
                ),
            )
        ]

    def _notifications(self, fresh: bool) -> list[DegradedBlockView]:
        """Each channel whose recent sends fail or wait, by name."""
        reading = self._known(self._deliveries, self._read_deliveries, fresh)
        if reading.value is None and reading.error is not None:
            return [_unchecked("notifications", "Notifications", reading.error)]
        return [
            DegradedBlockView(
                block="notifications",
                subject=channel,
                message=f"{_CHANNEL_WORDS[channel]} messages: {text}",
            )
            for channel, text in reading.value or []
        ]

    def _read_deliveries(self) -> list[tuple[str, str]]:
        from stonks.app.status_board.probes._common import delivery_result, recent_deliveries

        cfg = self._settings().status_board
        out: list[tuple[str, str]] = []
        with self._ctx.state() as state:
            for channel in _CHANNEL_WORDS:
                found = recent_deliveries(
                    state,
                    channel,
                    now=self._clock(),
                    window_hours=cfg.delivery_window_hours,
                    pending_minutes=cfg.delivery_pending_minutes,
                )
                level, text = delivery_result(found, degraded_at=cfg.delivery_degraded_fraction)
                if level != "up":
                    out.append((channel, text))
        return out

    def _streaming(self, fresh: bool) -> list[DegradedBlockView]:
        """The live price stream, only while ``[streaming] enabled``."""
        if not self._settings().streaming.enabled:
            return []
        reading = self._known(self._streams, self._read_streams, fresh)
        if reading.value is None and reading.error is not None:
            return [_unchecked("streaming", "The live price stream", reading.error)]
        return [
            DegradedBlockView(block="streaming", subject=engine, message=text)
            for engine, text in reading.value or []
        ]

    def _read_streams(self) -> list[tuple[str, str]]:
        from stonks.engine.status import EngineStatusStore

        settings = self._settings()
        now = self._clock()
        stale = timedelta(seconds=settings.streaming.monitor.stale_after_seconds)
        out: list[tuple[str, str]] = []
        for status in EngineStatusStore(settings.state.path).read_all():
            if status.stopped_at is not None:
                continue
            if not status.is_live(now, stale_after=stale):
                quiet = _duration(max(0.0, (now - status.updated_at).total_seconds()))
                text = f"The live engine has not reported for {quiet}. Daily prices still work."
                out.append((status.engine_id, text))
            elif status.stream is not None and status.stream.state in ("backoff", "failed"):
                text = "The live price stream is down and tries to reconnect. Daily prices work."
                out.append((status.engine_id, text))
        return out

    @staticmethod
    def _known[T](cache: LastKnown[T], read: Callable[[], T], fresh: bool) -> Reading[T]:
        """A bounded read that never raises: ``error`` says why instead."""
        if not fresh:
            return cache.peek()
        try:
            return cache.get(read)
        except Exception as exc:  # nothing known yet and the read failed
            return Reading(value=None, age_seconds=None, refreshing=False, error=str(exc))

    def _lake(self, fresh: bool) -> list[DegradedBlockView]:
        """The lake file does not open (REQ-DATA-STORE-14). Memory only."""
        problem = self._ctx.lake_problem
        if problem is None:
            return []
        sentence = problem[0].upper() + problem[1:].rstrip(".")
        message = f"{sentence}. Pages that read market data stay empty until it opens."
        return [DegradedBlockView(block="lake", message=message)]

    def _backfill_status(self, fresh: bool) -> list[DegradedBlockView]:
        reading = self._backfill.status_reading()
        age = reading.age_seconds
        if reading.refreshing:
            ran = _duration(reading.running_seconds or 0.0)
            tail = (
                " and no counts have been read yet."
                if age is None
                else f", so the counts shown are {_duration(age)} old."
            )
            message = f"The backfill status is slow to refresh: a read has run for {ran}{tail}"
        elif reading.error is not None and reading.value is not None:
            shown = "" if age is None else f", so the counts shown are {_duration(age)} old"
            message = f"The backfill status could not be refreshed ({reading.error}){shown}."
        elif reading.error is not None:  # failed with nothing read yet
            message = f"The backfill status could not be read ({reading.error})."
        else:
            return []
        return [DegradedBlockView(block="backfill_status", message=message, age_seconds=age)]

    def _state_queries(self, fresh: bool) -> list[DegradedBlockView]:
        minutes = self._settings().production.health.slow_query_window_minutes
        recent = state_store.recent_slow_queries(within_seconds=minutes * 60.0)
        if not recent:
            return []
        n = len(recent)
        slowest = max(q.seconds for q in recent)
        noun = "query" if n == 1 else "queries"
        limit = f"{state_store.SLOW_QUERY_SECONDS:g}"
        message = (
            f"{n} state database {noun} took longer than {limit} s in the last "
            f"{minutes} minutes (the slowest took {slowest:.1f} s)."
        )
        latest = max(q.at for q in recent)
        return [
            DegradedBlockView(
                block="state_queries",
                message=message,
                age_seconds=round(max(0.0, time.time() - latest), 1),
            )
        ]

    def _assistant_model(self, fresh: bool) -> list[DegradedBlockView]:
        if not self._settings().assistant.enabled:
            return []
        if not fresh:
            reading = self._ping.peek()
            return [] if reading.value is None else [_offline(reading.value)]
        cfg = self._assistant.config
        if not cfg.enabled:
            return []
        reading = self._ping.get(self._pinger(cfg), fresh_for=ASSISTANT_PING_EVERY_SECONDS)
        out = [] if reading.value is None else [_offline(reading.value)]
        # the model slot's own problems (CHAT-MODEL-34): memory only
        slot = getattr(self._assistant, "slot", None)
        if slot is not None:
            slot.probe_soon()
            out.extend(
                DegradedBlockView(block="assistant_model", subject=code, message=message)
                for code, message in slot.health()
            )
        return out

    def assistant_reachable(self) -> bool | None:
        """Whether the assistant model answered its last ping, for the
        status board: ``None`` while the assistant is off or before a ping
        finished. Shares the health report's ping (at most one every
        ``ASSISTANT_PING_EVERY_SECONDS``, bounded wait). Never raises."""
        try:
            cfg = self._assistant.config
            if not cfg.enabled:
                return None
            reading = self._ping.get(self._pinger(cfg), fresh_for=ASSISTANT_PING_EVERY_SECONDS)
        except Exception as exc:  # nothing known yet and the ping itself broke
            _log.warning("degraded.assistant_ping_failed", error=str(exc))
            return False
        if reading.age_seconds is None:
            return None
        return reading.value is None

    def _pinger(self, cfg: AssistantConfig) -> Callable[[], str | None]:
        def ping() -> str | None:
            """The endpoint's error, or ``None`` when it answers."""
            model = self._assistant.model_factory(cfg)
            try:
                anyio.run(model.ping)
            except ModelError as exc:
                return str(exc)
            except Exception as exc:  # e.g. a malformed base_url: offline all the same
                return f"{type(exc).__name__}: {exc}"
            return None

        return ping

    def _lab_jobs(self, fresh: bool) -> list[DegradedBlockView]:
        minutes = self._settings().production.health.stalled_lab_job_minutes
        now = self._clock()
        since = now - timedelta(minutes=minutes)
        try:
            reading = (
                self._stalled.get(lambda: self._jobs.stalled(LAB_JOB_KINDS, since=since))
                if fresh
                else self._stalled.peek()
            )
        except Exception as exc:  # nothing known yet and the read failed
            reading = Reading[list[StalledJob]](
                value=None, age_seconds=None, refreshing=False, error=str(exc)
            )
        if reading.value is None and reading.error is not None:
            return [
                DegradedBlockView(
                    block="lab_job",
                    message=f"The lab jobs could not be checked ({reading.error}).",
                )
            ]
        out: list[DegradedBlockView] = []
        for item in reading.value or []:
            job = item.job
            quiet = max(0.0, (now - item.last_progress_at).total_seconds())
            kind = _KIND_WORDS.get(job.kind, job.kind.replace("_", " "))
            step = f", last step: {job.message}" if job.message else ""
            out.append(
                DegradedBlockView(
                    block="lab_job",
                    subject=job.id,
                    age_seconds=quiet,
                    message=(
                        f"The {kind} job {job.id} has made no progress for {_duration(quiet)} "
                        f"({job.progress:.0%} done{step})."
                    ),
                )
            )
        return out


def _unchecked(block: DegradedBlock, what: str, error: str) -> DegradedBlockView:
    return DegradedBlockView(block=block, message=f"{what} could not be checked ({error}).")


def _offline(error: str) -> DegradedBlockView:
    return DegradedBlockView(
        block="assistant_model",
        message=(
            f"The assistant model is offline ({error}). "
            "The assistant cannot answer until it is back."
        ),
    )


def _duration(seconds: float) -> str:
    """``40 s``, ``5 min``, ``1.6 h``, ``3 days``."""
    if seconds < 60:
        return f"{round(seconds)} s"
    if seconds < 3600:
        return f"{round(seconds / 60)} min"
    if seconds < 48 * 3600:
        return f"{_short(seconds / 3600)} h"
    return f"{_short(seconds / 86400)} days"


def _short(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")
