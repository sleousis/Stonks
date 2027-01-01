"""ScreenerService: run screens, keep your saved ones, and turn a screen
into a stored universe for the lab (roadmap 20.8).

- Running a screen and reading saved screens need ``data.read``. A screen
  over ``[screener] max_candidates`` is a 422 that says how to narrow it.
  ``size`` counts the candidates first, and a big screen runs as the
  ``screen_run`` background job with progress (roadmap 20.11). A screen
  inside a request stops after ``request_seconds`` and is refused with
  ``needs_job`` (REQ-UNIV-XC-2). Results are
  reused for a short time per spec and date, and dropped when the lake's
  data changes (REQ-UNIV-SCR-13). A screen that fails on the lake says so
  in a plain sentence, with the raw error for admins only
  (REQ-UNIV-SCR-25). Saving,
  changing and deleting one need ``portfolio.manage`` (your own workspace,
  like watchlists). Another person's screen reads as missing (404).
- Saving a screen as a universe is research work (``lab.run``). The
  default ``rule`` mode stores a ``rule`` universe that runs the screen at
  each rebalance date, so the lab sees the names the screen picked on each
  day, dead ones too (P14). ``snapshot`` stores today's matches as a
  ``list``, which carries survivorship bias; the result says so.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Self

import duckdb
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.accounts.audit import iso_now
from stonks.app.context import AppContext
from stonks.app.errors import (
    AppError,
    ConflictError,
    NeedsJobError,
    NotFoundError,
    ValidationError,
)
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.last_known import SingleFlight
from stonks.app.ranking import RankingService
from stonks.app.serialize import UtcDatetime
from stonks.app.undo import put_back
from stonks.app.universes import UniverseCreate, UniverseService, UniverseView
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.progress import step
from stonks.core.text import one_line
from stonks.core.timebox import TimeLimitExceeded, time_limit
from stonks.factors.ranking_ref import FrozenRanking
from stonks.factors.registry import resolve_factor
from stonks.ingest.data_dependencies import (
    KINDS,
    DataKind,
    describe,
    index_universe_ids,
    kinds_for_metrics,
)
from stonks.logging import get_logger
from stonks.screener import (
    ScreenResult,
    ScreenSpec,
    TooManyCandidates,
    all_metrics,
    run_screen,
)
from stonks.screener.cache import ScreenCache, cache_key, data_stamp
from stonks.screener.data import reads_statements
from stonks.screener.engine import MetricRanges, Progress, candidates, metric_ranges
from stonks.screener.factor_metric import FACTOR_PREFIX, ranking_ref_of
from stonks.screener.metrics.base import MetricGroup, MetricUnit
from stonks.screener.settings import ScreenerSettings
from stonks.screener.spec import MAX_FILTERS, known_metric
from stonks.store.busy import is_lock_busy
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.store.undo import delete_for_undo
from stonks.universes.base import UNIVERSE_ID_PATTERN

#: Most saved screens one person may keep.
MAX_SCREENS = 100
#: A snapshot universe holds at most this many tickers.
MAX_SNAPSHOT = 5000
#: Default history of a rule universe made from a screen.
DEFAULT_RULE_DAYS = 365
#: How long a request waits for the same screen somebody else is running.
SHARED_RUN_WAIT_SECONDS = 30.0
#: The background job that runs a large screen (roadmap 20.11).
SCREEN_RUN_JOB = "screen_run"

#: The ``needs_job`` message of a screen that is too slow for a request.
_RUN_AS_JOB = (
    "This screen takes longer than a request may. Run it as a background job "
    "(POST /api/screener/jobs), or narrow it."
)

_log = get_logger("stonks.app.screener")


class ScreenFailedError(AppError):
    """A screen stopped on an error from the lake. Everyone reads a plain
    sentence; admins also get the raw error (REQ-UNIV-SCR-25)."""

    title = "Screen failed"
    code = "screen_failed"
    http_status = 500

    def __init__(self) -> None:
        super().__init__(
            "The screen could not be read from the market data. Try again. "
            "If it happens again, ask an admin to look at the details."
        )


class MetricView(BaseModel):
    id: str
    label: str
    group: MetricGroup
    unit: MetricUnit
    description: str


class ScreenPresetView(BaseModel):
    """A named starting screen (REQ-UNIV-SCR-21): open it, change it, save it."""

    id: str
    name: str
    description: str
    spec: ScreenSpec


class ScreenRunRequest(BaseModel):
    """Run ``spec``, or one of your saved screens by ``screen_id``."""

    model_config = ConfigDict(extra="forbid")

    spec: ScreenSpec | None = None
    screen_id: str | None = Field(default=None, max_length=64)
    #: The day to screen on (default today).
    as_of: date | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.spec is None) == (self.screen_id is None):
            raise ValueError("give either spec or screen_id")
        return self


class MetricRangesRequest(BaseModel):
    """Which metrics to measure over the candidates of ``spec``."""

    model_config = ConfigDict(extra="forbid")

    #: Where to look. Its metric filters are not applied.
    spec: ScreenSpec = Field(default_factory=ScreenSpec)
    metrics: list[str] = Field(min_length=1, max_length=MAX_FILTERS)
    #: The day to read (default today).
    as_of: date | None = None

    @field_validator("metrics")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        return [known_metric(m) for m in dict.fromkeys(v)]


class ScreenSize(BaseModel):
    """How big a screen is before any metric is read, and how to run it."""

    as_of: date
    #: Tickers the rule (and the universe) keep on the date.
    candidates: int
    max_candidates: int
    job_threshold: int
    #: More candidates than the cap: the screen would fail. Narrow it.
    over_cap: bool
    #: Big enough to run as a background job with progress.
    use_job: bool


def _name(v: str | None) -> str | None:
    if v is None:
        return None
    v = one_line(v)
    if not v:
        raise ValueError("name must not be blank")
    return v


class SavedScreenView(BaseModel):
    id: str
    name: str
    spec: ScreenSpec
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SavedScreenCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    spec: ScreenSpec

    @field_validator("name")
    @classmethod
    def _clean(cls, v: str | None) -> str | None:
        return _name(v)


class SavedScreenUpdate(BaseModel):
    """Rename, replace the spec, or both. Unset fields stay."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    spec: ScreenSpec | None = None

    @field_validator("name")
    @classmethod
    def _clean(cls, v: str | None) -> str | None:
        return _name(v)


class ScreenUniverseRequest(BaseModel):
    """Store a screen (``spec`` or ``screen_id``) as a universe."""

    model_config = ConfigDict(extra="forbid")

    universe_id: str = Field(pattern=UNIVERSE_ID_PATTERN)
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    spec: ScreenSpec | None = None
    screen_id: str | None = Field(default=None, max_length=64)
    #: ``rule``: rerun the screen at each rebalance date (point in time).
    #: ``snapshot``: today's matches as a fixed list (survivorship bias).
    mode: Literal["rule", "snapshot"] = "rule"
    #: Rule mode: first rebalance date (default a year ago).
    start: date | None = None
    #: Rule mode: last date (default open, up to each refresh).
    end: date | None = None
    rebalance: Literal["weekly", "monthly", "quarterly"] = "monthly"
    #: Queue the refresh that fills the members (a background job).
    refresh: bool = True
    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Why. Needed only for the universe the daily trading run trades.",
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.spec is None) == (self.screen_id is None):
            raise ValueError("give either spec or screen_id")
        if self.mode == "snapshot" and (self.start or self.end):
            raise ValueError("start and end are for rule mode")
        if self.start and self.end and self.start > self.end:
            raise ValueError("start must be on or before end")
        return self


class ScreenUniverseView(BaseModel):
    universe: UniverseView
    #: The refresh job that fills the members (``None`` when not asked).
    refresh_job: Job | None = None
    warnings: list[str] = Field(default_factory=list)


def _view(row: sqlite3.Row) -> SavedScreenView:
    r = dict(row)
    return SavedScreenView(
        id=r["id"],
        name=r["name"],
        spec=ScreenSpec.model_validate_json(r["spec_json"]),
        created_at=datetime.fromisoformat(r["created_at"]),
        updated_at=datetime.fromisoformat(r["updated_at"]),
    )


def _spec_json(spec: ScreenSpec) -> str:
    return json.dumps(spec.model_dump(mode="json", exclude_defaults=True), sort_keys=True)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ScreenerService:
    def __init__(
        self,
        context: AppContext,
        universes: UniverseService,
        runner: JobRunner | None = None,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._ctx = context
        self._universes = universes
        self._runner = runner
        self._rankings = RankingService(context)
        self._clock = clock
        settings = self._settings()
        self._cache = ScreenCache(settings.cache_seconds, settings.cache_entries)
        #: One run per spec and date at a time (REQ-QUAL-RES-3).
        self._runs: SingleFlight[ScreenResult] = SingleFlight(wait_seconds=SHARED_RUN_WAIT_SECONDS)
        if runner is not None:
            # a read-only research job: general lane, stoppable by its owner
            runner.register(
                SCREEN_RUN_JOB, self._handle_run, cancellable=True, operation=False, restart="rerun"
            )

    def _today(self) -> date:
        return self._clock().date()

    def _settings(self) -> ScreenerSettings:
        """``[screener]``, read on each call so a changed setting applies."""
        return getattr(self._ctx.settings, "screener", None) or ScreenerSettings()

    # ---- metrics and runs ------------------------------------------------------------

    @staticmethod
    def metrics() -> list[MetricView]:
        """Every metric a screen may filter or sort on."""
        return [
            MetricView(
                id=m.id, label=m.label, group=m.group, unit=m.unit, description=m.description
            )
            for m in all_metrics()
        ]

    @staticmethod
    def presets() -> list[ScreenPresetView]:
        """The named preset screens, in the order the console offers them."""
        from stonks.screener.presets import screen_presets

        return [
            ScreenPresetView(id=p.id, name=p.name, description=p.description, spec=p.spec)
            for p in screen_presets()
        ]

    def run(
        self, principal: Principal, request: ScreenRunRequest, *, bounded: bool = False
    ) -> ScreenResult:
        """Run a screen now. 422 over the candidate cap. A repeat of the same
        spec and date within ``[screener] cache_seconds`` is served from
        the cache. ``bounded`` (a request) raises :class:`NeedsJobError` once
        ``request_seconds`` have passed."""
        require(principal, Permission.READ)
        spec, as_of = self._resolve(principal, request)
        return self._run(spec, as_of, too_slow=_RUN_AS_JOB if bounded else None)

    def size(
        self, principal: Principal, request: ScreenRunRequest, *, bounded: bool = False
    ) -> ScreenSize:
        """Count the candidates (no metric is read) and say whether the
        screen is over the cap or big enough for the background job.
        ``bounded`` as in :meth:`run`."""
        require(principal, Permission.READ)
        spec, as_of = self._resolve(principal, request)
        settings = self._settings()
        with self._ctx.lake() as lake:
            try:
                with self._limit(lake, _RUN_AS_JOB if bounded else None):
                    count = len(candidates(lake, spec, as_of))
            except KeyError as exc:
                raise NotFoundError(str(exc.args[0]) if exc.args else str(exc)) from None
            except TimeLimitExceeded:
                raise NeedsJobError(_RUN_AS_JOB) from None
        over = count > settings.max_candidates
        return ScreenSize(
            as_of=as_of,
            candidates=count,
            max_candidates=settings.max_candidates,
            job_threshold=settings.job_threshold,
            over_cap=over,
            use_job=not over and count > settings.job_threshold,
        )

    def ranges(
        self, principal: Principal, request: MetricRangesRequest, *, bounded: bool = False
    ) -> MetricRanges:
        """The lowest and highest value of each metric among the candidates,
        as a hint next to a filter (REQ-UNIV-SCR-20). 422 over the candidate
        cap, ``bounded`` as in :meth:`run`."""
        require(principal, Permission.READ)
        asked = ScreenRunRequest(spec=request.spec, as_of=request.as_of)
        spec, as_of = self._resolve(principal, asked)
        cap = self._settings().max_candidates
        with self._ctx.lake() as lake:
            try:
                with self._limit(lake, _RUN_AS_JOB if bounded else None):
                    return metric_ranges(lake, spec, request.metrics, as_of, max_candidates=cap)
            except KeyError as exc:
                raise NotFoundError(str(exc.args[0]) if exc.args else str(exc)) from None
            except TooManyCandidates as exc:
                raise ValidationError(str(exc)) from None
            except TimeLimitExceeded:
                raise NeedsJobError(_RUN_AS_JOB) from None

    def submit(self, principal: Principal, request: ScreenRunRequest) -> Job:
        """Queue the screen as a background job with progress. The spec is
        fixed at submit time (a saved screen is read now, as its owner)."""
        require(principal, Permission.READ)
        if self._runner is None:
            raise ConflictError("background screens need the job runner")
        spec, as_of = self._resolve(principal, request)
        params = {"spec": spec.model_dump(mode="json"), "as_of": as_of.isoformat()}
        return self._runner.submit(SCREEN_RUN_JOB, params, owner_id=principal.user_id)

    def _resolve(self, principal: Principal, request: ScreenRunRequest) -> tuple[ScreenSpec, date]:
        spec = request.spec or self.get(principal, request.screen_id or "").spec
        if spec.base_currency is None:
            spec = spec.model_copy(update={"base_currency": self.default_currency(principal)})
        self._check_universe(principal, spec)
        return self._pinned(principal, spec), request.as_of or self._today()

    def _pinned(self, principal: Principal, spec: ScreenSpec) -> ScreenSpec:
        """``spec`` with each ranking system it names written out whole, at
        its newest version unless the spec names one (REQ-LEAD-RANK-2). A
        version the spec already holds stays, whatever became of the system.
        Held text comes from the caller too, so its factors are checked like
        a saved system's."""
        rename: dict[str, str] = {}
        rankings: dict[str, str] = {}
        for metric in spec.shown_metrics():
            named = ranking_ref_of(metric)
            if named is None:
                continue
            ref = metric.removeprefix(FACTOR_PREFIX)
            text = self._rankings.freeze(
                principal.user_id, spec.rankings.get(ref, ref), standalone=True
            )
            frozen = FrozenRanking.read(text)
            assert frozen is not None  # freeze wrote it
            ref = frozen.ref
            rename[metric] = f"{FACTOR_PREFIX}{ref}"
            rankings[ref] = text
        if not rankings and not spec.rankings:
            return spec
        return spec.with_metrics(rename, rankings)

    def _check_universe(self, principal: Principal, spec: ScreenSpec | None) -> None:
        """A screen may only range over a universe the person can see: a
        private one of someone else's reads as missing (REQ-UNIV-SET-23)."""
        if spec is not None and spec.universe_id is not None:
            self._universes.check_known(principal, spec.universe_id)

    def default_currency(self, principal: Principal) -> str | None:
        """The person's first portfolio currency, the base money metrics are
        compared in unless a screen names another (Owner UNIV3). ``None``
        when the person has no portfolio: each row keeps its own currency.
        ``created_at`` counts whole seconds, so a same-second tie goes to
        the row inserted first (``rowid``), not to the random id."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT base_currency FROM portfolios WHERE owner_id = ?"
                " AND status != 'archived' ORDER BY created_at, rowid LIMIT 1",
                [principal.user_id],
            )
        code = str(rows[0]["base_currency"] or "").strip().upper() if rows else ""
        return code if len(code) == 3 and code.isalpha() else None

    def _handle_run(self, params: dict[str, Any], ctx: JobContext) -> ScreenResult:
        spec = ScreenSpec.model_validate(params["spec"])
        as_of = date.fromisoformat(params["as_of"])

        with step("screen", "Screening") as screening:

            def progress(fraction: float, message: str) -> None:
                ctx.check_cancelled()
                screening.detail(message)
                ctx.progress(fraction, message)

            return self._run(spec, as_of, progress=progress, job=ctx)

    def _limit(self, lake: DuckDBLake, too_slow: str | None) -> AbstractContextManager[None]:
        if too_slow is None:
            return nullcontext()
        return time_limit(self._settings().request_seconds, lake.interrupt)

    def _run(
        self,
        spec: ScreenSpec,
        as_of: date,
        progress: Progress | None = None,
        *,
        too_slow: str | None = None,
        job: JobContext | None = None,
    ) -> ScreenResult:
        """The cached result, or one run shared by everyone asking for the
        same screen now. ``too_slow``: stop after ``request_seconds`` and say this.
        A cancel of ``job`` stops the wait or the query that is
        running."""
        with self._ctx.lake() as lake:
            stamp = data_stamp(lake)
        hit = self._cache.get(spec, as_of, stamp=stamp)
        if hit is not None:
            _log.info("screener.cache_hit", as_of=as_of.isoformat())
            return self._with_data_updates(spec, hit.model_copy(update={"cached": True}))
        result = self._runs.run(
            # a job never shares the answer of a request that gave up early
            (cache_key(spec, as_of, stamp), too_slow),
            lambda: self._measure(spec, as_of, progress, too_slow=too_slow, job=job, stamp=stamp),
            what="this screen",
            poll=job.check_cancelled if job is not None else None,
        )
        return self._with_data_updates(spec, result)

    def _with_data_updates(self, spec: ScreenSpec, result: ScreenResult) -> ScreenResult:
        """REQ-DATA-LOSS-7: name when the fundamentals and index membership
        it reads last updated. A busy lake leaves them out, never the result."""
        try:
            with self._ctx.lake() as lake:
                kinds: set[DataKind] = set(kinds_for_metrics(result.metrics))
                if any(reads_statements(resolve_factor(t)) for t in spec.rankings.values()):
                    kinds.add("fundamentals")
                if spec.universe_id is not None and spec.universe_id in index_universe_ids(lake):
                    kinds.add("index_membership")
                ordered: list[DataKind] = [k for k in KINDS if k in kinds]
                updates = describe(lake, ordered, self._ctx.settings.production.data_age)
        except Exception as exc:
            _log.warning("screener.data_updates_unreadable", error=str(exc))
            return result
        return result.model_copy(update={"data_updates": updates}) if updates else result

    def _measure(
        self,
        spec: ScreenSpec,
        as_of: date,
        progress: Progress | None,
        *,
        too_slow: str | None,
        job: JobContext | None,
        stamp: str,
    ) -> ScreenResult:
        with self._ctx.lake() as lake:
            stop = job.interrupting(lake.interrupt) if job is not None else nullcontext()
            try:
                with stop, self._limit(lake, too_slow):
                    result = run_screen(
                        lake,
                        spec,
                        as_of,
                        max_candidates=self._settings().max_candidates,
                        progress=progress,
                        now=self._clock(),
                    )
            except TimeLimitExceeded:
                raise NeedsJobError(too_slow or "") from None
            except KeyError as exc:
                raise NotFoundError(str(exc.args[0]) if exc.args else str(exc)) from None
            except TooManyCandidates as exc:
                raise ValidationError(str(exc)) from None
            except duckdb.Error as exc:
                # a cancel or a busy lake is not a broken screen
                cancelled = job is not None and job.cancel_requested
                if isinstance(exc, duckdb.InterruptException) or cancelled or is_lock_busy(exc):
                    raise
                _log.warning("screener.failed", error=str(exc), error_type=type(exc).__name__)
                raise ScreenFailedError().with_detail(f"{type(exc).__name__}: {exc}") from exc
        self._cache.put(spec, as_of, result, stamp=stamp)
        return result

    # ---- saved screens -----------------------------------------------------------------

    def list(self, principal: Principal) -> list[SavedScreenView]:
        """Your saved screens, oldest first."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT * FROM screens WHERE owner_id = ? ORDER BY created_at, id",
                [principal.user_id],
            )
        return [_view(r) for r in rows]

    def get(self, principal: Principal, screen_id: str) -> SavedScreenView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return _view(self._owned(state, principal, screen_id))

    def create(self, principal: Principal, body: SavedScreenCreate) -> SavedScreenView:
        require(principal, Permission.PORTFOLIO_MANAGE)
        self._check_universe(principal, body.spec)
        spec = self._pinned(principal, body.spec)
        now = iso_now()
        sid = f"scr_{secrets.token_hex(6)}"
        with self._ctx.state() as state, state.transaction():
            self._check_room(state, principal)
            self._check_name(state, principal, body.name, None)
            state.execute(
                "INSERT INTO screens (id, owner_id, name, spec_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [sid, principal.user_id, body.name, _spec_json(spec), now, now],
            )
            return _view(self._owned(state, principal, sid))

    def update(
        self, principal: Principal, screen_id: str, body: SavedScreenUpdate
    ) -> SavedScreenView:
        require(principal, Permission.PORTFOLIO_MANAGE)
        self._check_universe(principal, body.spec)
        spec = None if body.spec is None else self._pinned(principal, body.spec)
        with self._ctx.state() as state, state.transaction():
            row = dict(self._owned(state, principal, screen_id))
            name = body.name if body.name is not None else row["name"]
            spec_json = _spec_json(spec) if spec is not None else row["spec_json"]
            if name != row["name"]:
                self._check_name(state, principal, name, screen_id)
            state.execute(
                "UPDATE screens SET name = ?, spec_json = ?, updated_at = ? WHERE id = ?",
                [name, spec_json, iso_now(), screen_id],
            )
            return _view(self._owned(state, principal, screen_id))

    def delete(self, principal: Principal, screen_id: str) -> None:
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state, state.transaction():
            self._owned(state, principal, screen_id)
            delete_for_undo(state, principal.user_id, "screen", screen_id, table="screens")

    def restore(self, principal: Principal, screen_id: str) -> SavedScreenView:
        """Put a screen you just deleted back, with its alert (REQ-UX-SAFE-9)."""
        require(principal, Permission.PORTFOLIO_MANAGE)
        with self._ctx.state() as state, state.transaction():
            self._check_room(state, principal)
            put_back(
                state,
                principal,
                "screen",
                screen_id,
                taken="you have a new screen with this name. Rename it, then undo again",
            )
            return _view(self._owned(state, principal, screen_id))

    # ---- save as a universe ------------------------------------------------------------

    def to_universe(
        self, principal: Principal, request: ScreenUniverseRequest
    ) -> ScreenUniverseView:
        require(principal, Permission.LAB_RUN)
        saved = self.get(principal, request.screen_id) if request.screen_id else None
        spec = request.spec or (saved.spec if saved else ScreenSpec())
        if spec.universe_id == request.universe_id:
            raise ValidationError("a screen universe cannot start from itself")
        self._check_universe(principal, spec)
        spec = self._pinned(principal, spec)
        warnings: list[str] = []
        description = request.description or (f"screen {saved.name!r}" if saved else None)
        if request.mode == "rule":
            start = request.start or self._today() - timedelta(days=DEFAULT_RULE_DAYS)
            body: dict[str, object] = spec.model_dump(mode="json", exclude_defaults=True)
            body |= {"start": start.isoformat(), "rebalance": request.rebalance}
            if request.end is not None:
                body["end"] = request.end.isoformat()
            create = UniverseCreate(
                id=request.universe_id,
                kind="rule",
                name=request.name,
                description=description,
                spec=body,
                reason=request.reason,
            )
        else:
            result = self._run(
                spec,
                self._today(),
                too_slow="This screen is too slow to save as today's matches. Save it as a "
                "rule, which runs as a background job, or narrow it.",
            )
            tickers = [r.ticker for r in result.rows]
            if not tickers:
                raise ValidationError("the screen matched no ticker today")
            if len(tickers) > MAX_SNAPSHOT:
                raise ValidationError(f"a snapshot holds at most {MAX_SNAPSHOT} tickers")
            # Survivorship bias (P14), said in words a trader reads (R22).
            warnings.append(
                "Today's matches are a fixed list. Companies that failed, merged or "
                "were delisted since are missing, so a backtest on it looks better "
                "than trading it would have been. Save it as a rule to rerun the "
                "screen on each rebalance."
            )
            create = UniverseCreate(
                id=request.universe_id,
                kind="list",
                name=request.name,
                description=description,
                spec={"tickers": tickers},
                reason=request.reason,
            )
        universe = self._universes.create(create, principal)
        job = (
            self._universes.submit_refresh(
                universe.id, owner_id=principal.user_id, principal=principal
            )
            if request.refresh
            else None
        )
        _log.info(
            "screener.universe_saved",
            universe_id=universe.id,
            mode=request.mode,
            screen_id=request.screen_id,
        )
        return ScreenUniverseView(universe=universe, refresh_job=job, warnings=warnings)

    # ---- helpers -------------------------------------------------------------------------

    @staticmethod
    def _check_room(state: SqliteState, principal: Principal) -> None:
        count = state.sql("SELECT COUNT(*) FROM screens WHERE owner_id = ?", [principal.user_id])[
            0
        ][0]
        if int(count) >= MAX_SCREENS:
            raise ConflictError(
                f"you can keep at most {MAX_SCREENS} saved screens. Delete one first"
            )

    @staticmethod
    def _owned(state: SqliteState, principal: Principal, screen_id: str) -> sqlite3.Row:
        rows = state.sql(
            "SELECT * FROM screens WHERE id = ? AND owner_id = ?", [screen_id, principal.user_id]
        )
        if not rows:
            raise NotFoundError(f"no screen with id {screen_id!r}")
        return rows[0]

    @staticmethod
    def _check_name(
        state: SqliteState, principal: Principal, name: str, except_id: str | None
    ) -> None:
        rows = state.sql(
            "SELECT id FROM screens WHERE owner_id = ? AND name = ? AND id != ?",
            [principal.user_id, name, except_id or ""],
        )
        if rows:
            raise ConflictError(f"you already have a screen named {name!r}")
