"""IngestService — the ``ingest_runs`` ledger and triggering an ingest run
through :class:`IngestPipeline` with the configured data source."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Self

import pandas as pd
from pydantic import BaseModel, Field, field_validator, model_validator

from stonks.app import ingest_kinds
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.jobs import Job, JobContext, JobFailedWithResult, JobRunner
from stonks.app.ownership import sees_all
from stonks.app.pagination import Page
from stonks.app.part_cursor import PartCursor, park_asked
from stonks.app.reasons import PersonReason, person_reason
from stonks.app.serialize import UtcDatetime
from stonks.auth.principal import Principal
from stonks.config import SourceLicence
from stonks.core.interval import Interval
from stonks.core.progress import plan, step
from stonks.ingest.key_refusals import KEY_REFUSED_MESSAGE, is_refused
from stonks.ingest.metadata_bundle import MetadataPart
from stonks.ingest.pipeline import IngestPipeline, IngestRunResult
from stonks.ingest.redact import format_exception
from stonks.ingest.sources.eodhd import classify_asset_class
from stonks.ingest.sources.registry import (
    DEFAULT_SOURCE_ID,
    SOURCE_IDS,
    SourceConfigError,
    build_source,
)
from stonks.ingest.wiring import build_ingest_pipeline
from stonks.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from stonks.ingest.ensure import EnsureReport
    from stonks.options.ingest import OptionIngestResult

INGEST_JOB = "ingest"

#: Who an ingest the scheduler queued (no owner) is written to the audit
#: log as.
SCHEDULER_ACTOR = "service:scheduler"
#: An audit row lists the tickers themselves up to this many; above it,
#: only their count.
AUDIT_TICKERS = 50

_log = get_logger("stonks.app.ingest")

#: ``borrow``: IBKR's public short stock files into ``borrow_rates`` (the
#: ``ingest_borrow`` job, roadmap 19.14). It reads ``markets``, never
#: ``source`` or ``tickers``. ``options``: end-of-day option chains of
#: ``tickers`` (the underlyings) into the lake; with no tickers, of every
#: held and watched underlying (the ``options_chain_snapshot`` job, ADV3).
#: ``funds``: the holdings lists of ``tickers``; with no tickers, of every
#: fund held in any portfolio (the ``ingest_funds`` job, REQ-BOOKS-LT-8).
#: The kinds from ``macro`` on are in
#: :mod:`stonks.app.ingest_kinds`.
IngestKind = Literal[
    "prices",
    "intraday",
    "fundamentals",
    "metadata",
    "borrow",
    "options",
    "funds",
    "macro",
    "tvl",
    "fx",
    "filings",
    "insiders",
    "holdings",
    "facts",
    "aggregate",
    "all_intervals",
    "europe",
    "statement_audit",
    "stream_final",
    "estimates",
]
#: Mirrors ``stonks.ingest.sources.registry.SOURCE_IDS`` (a test pins it).
SourceId = Literal["eodhd", "yahoo", "defillama"]


class IngestRequest(BaseModel):
    kind: IngestKind
    #: Which configured data source to ingest from.
    source: SourceId = "eodhd"
    tickers: list[str] = []
    #: Fetch every ticker the source lists on this exchange (prices only).
    exchange: str | None = None
    since: date | None = None
    until: date | None = None
    #: Native intraday interval (``intraday``), e.g. ``5m``, or the stored
    #: interval to derive from (``aggregate``), e.g. ``1h``.
    interval: str | None = None
    #: IBKR short stock markets (``borrow`` only), e.g. ``usa``. Empty:
    #: ``[sources.ibkr_borrow] markets``.
    markets: list[str] = []
    #: ISO 3166-1 alpha-3 codes (``macro`` only), e.g. ``USA``.
    countries: list[str] = []
    #: Macro series keys (``macro`` only). Empty: the source's default one.
    #: ``["all"]``: its whole catalog.
    indicators: list[str] = []
    #: Chain names (``tvl`` only), e.g. ``ethereum``.
    chains: list[str] = []
    #: Currency pairs, base then quote (``fx`` only), e.g. ``EURUSD``. Empty:
    #: every pair the portfolios need (the ``ingest_fx`` job).
    pairs: list[str] = []
    #: Managers' numeric CIKs (``holdings`` only).
    filers: list[str] = []
    #: The coarser interval to derive (``aggregate`` only), e.g. ``4h``.
    target_interval: str | None = None
    #: First day of the intraday bars (``all_intervals`` only). Default: ``since``.
    intraday_since: date | None = None
    #: Only these parts of each company's data (``metadata`` only), e.g.
    #: ``splits``. Empty: every part.
    parts: list[MetadataPart] = []
    #: Keep option contracts that expire within this many days (``options`` only).
    max_expiry_days: int = Field(default=365, gt=0)
    #: Keep strikes within this share of the spot price (``options`` only).
    strike_band: float = Field(default=0.3, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.parts and self.kind != "metadata":
            raise ValueError("parts is only supported for kind='metadata'")
        if self.kind != "options" and (self.max_expiry_days, self.strike_band) != (365, 0.3):
            raise ValueError(
                "max_expiry_days and strike_band are only supported for kind='options'"
            )
        if self.kind == "borrow":
            from stonks.ingest.sources.ibkr_borrow import resolve_markets

            if self.markets:
                self.markets = resolve_markets(self.markets, ())
            return self
        if self.markets:
            raise ValueError("markets is only supported for kind='borrow'")
        if self.exchange and self.kind != "prices":
            raise ValueError("exchange discovery is only supported for kind='prices'")
        if self.since and self.until and self.since > self.until:
            raise ValueError("since must be on or before until")
        # A day of slack: a trader east of UTC may already be on tomorrow.
        latest = datetime.now(UTC).date() + timedelta(days=1)
        for name, day in (("since", self.since), ("until", self.until)):
            if day is not None and day > latest:
                raise ValueError(f"{name} {day.isoformat()} is in the future")
        if self.kind in ingest_kinds.RUNS:
            ingest_kinds.check(self)
            return self
        if not self.tickers and not self.exchange and self.kind not in ("options", "funds"):
            raise ValueError("provide tickers or exchange")
        if self.kind == "intraday" and not self.interval:
            raise ValueError("kind='intraday' requires interval")
        if self.kind == "fundamentals":
            others = [t for t in self.tickers if classify_asset_class(t) != "equity"]
            if others:
                raise ValueError(
                    "fundamentals are equity-only (income, balance sheet and cash flow "
                    f"statements), not for {', '.join(others)}. Use kind='metadata' for the "
                    "profile of a crypto, bond or commodity"
                )
        return self


class IngestStart(IngestRequest):
    """``POST /api/ingest/runs``: what to load, and why."""

    reason: PersonReason = None

    def request(self) -> IngestRequest:
        """What the job runs. The reason goes to the audit row only."""
        return IngestRequest.model_validate(self.model_dump(exclude={"reason"}))


class IngestQualityView(BaseModel):
    """A run's quality summary (``ingest_runs.quality_json``,
    REQ-DATA-ING-9): what was checked, set aside and warned about, and which
    tickers a fallback supplier served. An option run fills the quote counts."""

    bars_checked: int = 0
    bars_quarantined: int = 0
    #: Quarantined bars by reason.
    reasons: dict[str, int] = {}
    #: Quality warnings by code.
    warnings: dict[str, int] = {}
    warned_tickers: list[str] = []
    #: Ticker to the fallback source that supplied it.
    supplied_by: dict[str, str] = {}
    #: Option runs: chain quotes checked and flagged as crossed, one-sided
    #: or below intrinsic (``reasons`` counts them by flag, REQ-ADV-OPTDATA-11).
    quotes_checked: int = 0
    quotes_flagged: int = 0

    @classmethod
    def parse(cls, raw: Any) -> IngestQualityView | None:
        """The summary from the stored JSON (``None``: none stored)."""
        if raw is None:
            return None
        try:
            data = json.loads(raw) if isinstance(raw, str | bytes) else raw
            return cls.model_validate(data) if isinstance(data, dict) else None
        except (ValueError, TypeError):
            return None


class IngestRunView(BaseModel):
    id: int
    source: str
    kind: str
    started_at: UtcDatetime
    finished_at: UtcDatetime | None
    tickers_ok: int | None
    tickers_failed: int | None
    status: str | None
    #: A plain sentence anyone can read (REQ-DATA-ING-10).
    error: str | None
    #: The raw vendor error, for admins only (``None`` for everyone else).
    error_detail: str | None = None
    #: Bar and option runs: the run's quality summary (REQ-DATA-ING-9).
    quality: IngestQualityView | None = None
    #: Rows the run stored, when its kind counts them (option quotes,
    #: REQ-ADV-OPTDATA-17).
    rows_written: int | None = None

    @field_validator("started_at", "finished_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        # ``ingest_runs`` stores naive UTC times. Without a zone the JSON
        # reads as local time in a browser, so every time is sent with ``Z``.
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class IngestResultView(BaseModel):
    run_id: int
    kind: str
    status: str
    tickers_ok: int
    tickers_failed: int
    #: Bar and option runs: the run's quality summary (REQ-DATA-ING-9).
    quality: IngestQualityView | None = None
    #: Metadata runs only: the failed tickers whose splits or dividends could
    #: not be read.
    events_unread: list[str] = []
    #: The data provider did not answer, so tickers were left out. Asking
    #: again later can work.
    outage: bool = False


#: The part cursor's key for the tickers whose splits or dividends no part
#: of the job could read.
_UNREAD = "events_unread"

#: Why a source cannot be used when it failed to load, in plain words.
SOURCE_BROKEN = "this source could not be loaded, ask an admin"


class DataSourceInfo(BaseModel):
    id: SourceId
    #: Used when an ingest request names no source.
    default: bool
    #: Whether the source can be built from the current settings.
    configured: bool
    #: Why it is not configured (e.g. a missing API key), in plain words.
    detail: str | None = None
    #: The raw error of a source that failed to load. ``null`` for anyone but admins.
    error_detail: str | None = None
    #: What the source's licence allows, as ``[sources.<id>] licence`` records
    #: it (REQ-DATA-SRC-11). ``null`` for anyone but admins.
    licence: SourceLicence | None = None


def uses_source(request: IngestRequest) -> bool:
    """Whether the request fetches from ``request.source``."""
    if request.kind in ingest_kinds.RUNS:
        return request.kind in ingest_kinds.USES_SOURCE
    return request.kind != "borrow"


class IngestRuns:
    """Runs an :class:`IngestRequest` in this process. The app's ingest job
    and a shell command with the lake to itself both load data here, so a
    kind and its rules are written once (REQ-API-CLI-10)."""

    def __init__(
        self,
        context: AppContext,
        *,
        after_prices: Callable[[], None] | None = None,
        told: ingest_kinds.IngestTold | None = None,
    ) -> None:
        self._ctx = context
        #: Called after a daily prices ingest stored bars (the breadth card
        #: measures again in the background, so its next view is warm).
        self._after_prices = after_prices
        self._told = told or ingest_kinds.IngestTold()

    def run(self, request: IngestRequest, progress: JobContext | None = None) -> IngestResultView:
        """Run ``request``. As a job it parks between two tickers when the
        app restarts and goes on with the tickers left (REQ-OPS-CD-48)."""
        self._check_interval(request)
        cursor = PartCursor.of(progress)
        stop = park_asked(progress)
        if request.kind == "borrow":
            asked, part = self._run_borrow(request, cursor, stop)
        elif request.kind == "options":
            asked, part = self._run_options(request, cursor, stop)
        elif request.kind in ingest_kinds.RUNS:
            with self._ctx.lake() as lake:
                asked = list(request.tickers)
                part = ingest_kinds.RUNS[request.kind](self._ctx, request, lake, self._told)
        else:
            asked, part = self._run_pipeline(request, cursor, stop)
        self._told.result(part)
        total = (cursor or PartCursor()).add(asked, part)
        unread = [*total.state.get(_UNREAD, []), *getattr(part, "events_unread", ())]
        if unread:
            total.state = {**total.state, _UNREAD: unread}
        total.park_if_left()
        if request.kind == "prices" and total.tickers_ok and self._after_prices is not None:
            self._after_prices()
        return IngestResultView(
            run_id=part.run_id,
            kind=part.kind,
            # a part that stopped early is an error, whatever was stored before
            status=(
                part.status if cursor is None or getattr(part, "not_tried", ()) else total.status
            ),
            tickers_ok=total.tickers_ok,
            tickers_failed=total.tickers_failed,
            quality=IngestQualityView.parse(getattr(part, "quality", None)),
            events_unread=unread,
            outage=getattr(part, "outage", False),
        )

    def _run_pipeline(
        self, request: IngestRequest, cursor: PartCursor | None, stop: Callable[[], bool] | None
    ) -> tuple[list[str], IngestRunResult]:
        source = self._ctx.build_source(request.source)
        with self._ctx.lake() as lake:
            pipeline = build_ingest_pipeline(self._ctx.settings, source, lake, stop=stop)
            tickers = list(request.tickers)
            if cursor is not None:
                tickers = cursor.tickers_left
            elif not tickers and request.exchange:
                plan([("list", "Listing tickers", 1), ("fetch", "Fetching", 9)])
                with step("list", "Listing tickers", weight=1) as listing:
                    tickers = source.list_tickers(request.exchange)
                    listing.detail(f"{len(tickers)} tickers on {request.exchange}")
                if not tickers:
                    raise ValidationError(
                        f"{source.source_id} lists no tickers on {request.exchange!r}, "
                        "so nothing was loaded"
                    )
            elif not tickers and request.kind == "funds":
                # Found here, inside the job, so its parameters never name
                # what people hold (REQ-BOOKS-LT-8).
                from stonks.funds.held import held_funds

                with self._ctx.state() as state:
                    tickers = held_funds(state, lake)
            # the pipeline reports "Fetching", one ticker at a time
            result = self._dispatch(pipeline, request, tickers)
            if request.kind == "fundamentals" and tickers:
                # BL-36: the accounting identities of what just landed are
                # checked again.
                waiting = set(result.left)
                self._told.audited(
                    ingest_kinds.audit_statements_of(
                        self._ctx, lake, [t for t in tickers if t not in waiting]
                    )
                )
            return tickers, result

    def _run_borrow(
        self, request: IngestRequest, cursor: PartCursor | None, stop: Callable[[], bool] | None
    ) -> tuple[list[str], IngestRunResult]:
        from stonks.ingest.sources.ibkr_borrow import IbkrBorrowDataSource, resolve_markets

        cfg = self._ctx.settings.sources.ibkr_borrow
        markets = list(resolve_markets(request.markets, cfg.markets))
        if cursor is not None:
            markets = cursor.tickers_left
        source = IbkrBorrowDataSource.from_config(cfg)
        with self._ctx.lake() as lake:
            pipeline = build_ingest_pipeline(self._ctx.settings, source, lake, stop=stop)
            return markets, pipeline.run_borrow_rates(markets)

    def _run_options(
        self, request: IngestRequest, cursor: PartCursor | None, stop: Callable[[], bool] | None
    ) -> tuple[list[str], OptionIngestResult]:
        """End-of-day option chains (forward only, ADV2) of the named
        underlyings, or of every held and watched one (ADV3). One
        ``ingest_runs`` row with the underlyings that loaded and failed."""
        from stonks.options.data.budget import (
            estimate_calls,
            options_budget,
            request_cost,
            store_spent,
        )
        from stonks.options.ingest import OptionIngestResult, ingest_option_quotes
        from stonks.options.snapshot import snapshot_underlyings

        tickers = list(request.tickers)
        if cursor is not None:
            tickers = cursor.tickers_left
        elif not tickers:
            with self._ctx.state() as state:
                tickers = list(snapshot_underlyings(state))
        source = self._ctx.build_source(request.source)
        settings = self._ctx.settings
        with self._ctx.state() as state:
            # the backfill's daily allowance meters this run too (REQ-ADV-OPTDATA-15)
            budget = options_budget(settings, source, state)
        with self._ctx.lake() as lake:
            if not tickers:
                run_id = lake.open_ingest_run(source.source_id, "options")
                lake.close_ingest_run(run_id, 0, 0, "ok", rows_written=0)
                return [], OptionIngestResult(run_id=run_id, status="ok", rows=0)
            try:
                result = ingest_option_quotes(
                    source,
                    lake,
                    tickers,
                    since=request.since,
                    until=request.until,
                    max_expiry_days=request.max_expiry_days,
                    strike_band=request.strike_band,
                    stop=stop,
                    budget=budget,
                    calls_needed=estimate_calls(
                        len(tickers),
                        request.since,
                        request.until,
                        cost_per_request=request_cost(settings, source.source_id),
                    ),
                )
            finally:
                if budget is not None:
                    with self._ctx.state() as state:
                        store_spent(budget, state)
            return tickers, result

    def _dispatch(
        self, pipeline: IngestPipeline, req: IngestRequest, tickers: list[str]
    ) -> IngestRunResult:
        if req.kind == "prices":
            return pipeline.run_prices(tickers, since=req.since, until=req.until)
        if req.kind == "intraday":
            return pipeline.run_intraday_bars(
                tickers, Interval.parse(req.interval or ""), since=req.since, until=req.until
            )
        if req.kind == "fundamentals":
            return pipeline.run_fundamentals(tickers)
        if req.kind == "funds":
            return pipeline.run_fund_holdings(tickers)
        return pipeline.run_metadata(tickers, req.parts)

    @staticmethod
    def _check_interval(req: IngestRequest) -> None:
        if req.interval is not None:
            try:
                Interval.parse(req.interval)
            except (ValueError, TypeError) as exc:
                raise ValidationError(f"invalid interval {req.interval!r}: {exc}") from None


class IngestService(IngestRuns):
    """The ``ingest_runs`` ledger, and an ingest as a job."""

    def __init__(
        self,
        context: AppContext,
        runner: JobRunner,
        *,
        after_prices: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(context, after_prices=after_prices)
        self._runner = runner
        # DuckDB write-write conflicts: one lake writer at a time. A running
        # ingest can be cancelled: it stops once the ticker in flight is
        # stored (REQ-DATA-ING-8, the pipeline's cancel checkpoint).
        runner.register(
            INGEST_JOB,
            self._handle,
            lock="lake_write",
            restart="checkpoint",
            cancellable=True,
            on_cancel=self._audit_cancel,
        )

    def runs(
        self,
        *,
        kind: str | None = None,
        status: str | None = None,
        limit: int,
        offset: int,
        principal: Principal | None = None,
    ) -> Page[IngestRunView]:
        """The ledger, newest first. ``error_detail`` (the raw vendor error)
        is kept for admins and in-process callers only (REQ-DATA-ING-10)."""
        where: list[str] = []
        params: list[Any] = []
        if kind:
            where.append("kind = ?")
            params.append(kind)
        if status:
            where.append("status = ?")
            params.append(status)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._ctx.lake() as lake:
            total = int(lake.sql(f"SELECT COUNT(*) AS n FROM ingest_runs{clause}", params).n[0])
            df = lake.sql(
                f"SELECT * FROM ingest_runs{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        admin = sees_all(principal)
        items = [_run_view(_clean(r), admin=admin) for r in df.to_dict(orient="records")]
        return Page[IngestRunView](items=items, total=total, limit=limit, offset=offset)

    def submit(
        self,
        request: IngestRequest,
        *,
        owner_id: str | None = None,
        actor: str | None = None,
        priority: bool = False,
        reason: str | None = None,
    ) -> Job:
        """Queue an ingest on the ``lake_write`` lane and write its
        ``ingest.start`` audit row (P41). ``actor`` defaults to the owner,
        or the scheduler without one. ``priority`` (the scheduled split
        and price ingests a tick depends on) starts before older waiting lake writes
        (REQ-OPS-SCHED-20)."""
        self._validate(request)
        if uses_source(request):
            self._ctx.build_source(request.source)  # fail fast when it isn't configured
        job = self._runner.submit(
            INGEST_JOB, request.model_dump(mode="json"), owner_id=owner_id, priority=priority
        )
        why = {"reason": reason} if reason else {}
        self._audit(actor or _owner_actor(owner_id), "ingest.start", job.id, request, **why)
        return job

    def submit_as(self, body: IngestStart, principal: Principal) -> Job:
        """Queue an ingest for ``principal``, who says why when they are a
        person (REQ-QUAL-LIFT-2). The scheduler's split and price ingests
        (a service account's) are trading work and go first in the lane."""
        reason = person_reason(principal, body.reason)
        request = body.request()
        return self.submit(
            request,
            reason=reason,
            owner_id=principal.user_id,
            actor=principal.actor,
            priority=principal.kind == "service" and request.kind in ("metadata", "prices"),
        )

    def sources(self, principal: Principal | None = None) -> list[DataSourceInfo]:
        """Every data source the registry knows and whether it is usable.
        Why a source failed to load is raw text, so only admins read it
        (``error_detail``, REQ-DATA-SURF-14).
        Builds each source (no network) to find out; the configured test
        override (``source_factory``) is ignored here."""
        out: list[DataSourceInfo] = []
        admin = sees_all(principal)
        for sid in SOURCE_IDS:
            raw: str | None = None
            try:
                built = build_source(sid, self._ctx.settings.sources)
            except SourceConfigError as exc:
                configured, detail = False, str(exc)
            except Exception as exc:  # e.g. a vendor library failing to import
                configured, detail = False, SOURCE_BROKEN
                raw = format_exception(exc)
            else:
                configured, detail = True, None
                if is_refused(sid, built.key_fingerprint):
                    # REQ-DATA-SRC-13: refused until the key changes
                    configured, detail = False, KEY_REFUSED_MESSAGE
            out.append(
                DataSourceInfo(
                    id=sid,  # type: ignore[arg-type]
                    default=sid == DEFAULT_SOURCE_ID,
                    configured=configured,
                    detail=detail,
                    error_detail=raw if admin else None,
                    licence=getattr(self._ctx.settings.sources, sid).licence if admin else None,
                )
            )
        return out

    def _validate(self, req: IngestRequest) -> None:
        limit = self._ctx.settings.ingest.requests.max_tickers
        if len(req.tickers) > limit:
            raise ValidationError(
                f"too many tickers: {len(req.tickers)} asked, at most {limit} per ingest "
                "([ingest.requests] max_tickers)"
            )
        self._check_interval(req)

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> IngestResultView:
        request = IngestRequest.model_validate(params)
        try:
            view = self.run(request, progress=ctx)
            if view.tickers_failed and not view.tickers_ok:
                raise all_failed(self._ctx, view)
            return view
        except Exception as exc:
            if not ctx.cancel_requested:
                owner = self._runner.store.get(ctx.job_id).owner_id
                self._audit(
                    _owner_actor(owner),
                    "ingest.fail",
                    ctx.job_id,
                    request,
                    error=format_exception(exc),
                )
            raise

    def _audit_cancel(self, job: Job, actor: str) -> None:
        """The runner's cancel hook: one ``ingest.cancel`` row per cancel."""
        try:
            request = IngestRequest.model_validate(job.params)
        except Exception:  # an old row this release cannot read: count only
            request = None
        self._audit(actor, "ingest.cancel", job.id, request, status=job.status)

    def _audit(
        self,
        actor: str,
        action: str,
        job_id: str,
        request: IngestRequest | None,
        **extra: Any,
    ) -> None:
        """One audit row: the actor, the kind, the tickers or their count
        and the source (REQ-DATA-ING-15). A failed write is logged, never
        raised: the job it describes has already moved."""
        from stonks.accounts.audit import AuditLog

        details: dict[str, Any] = {}
        if request is not None:
            tickers = list(request.tickers)
            details = {
                "kind": request.kind,
                "source": request.source,
                "tickers": tickers if len(tickers) <= AUDIT_TICKERS else None,
                "ticker_count": len(tickers),
                "exchange": request.exchange,
            }
        details.update(extra)
        try:
            with self._ctx.state() as state:
                AuditLog(state).record(actor, action, "job", job_id, details=details)
        except Exception as exc:
            _log.error("ingest.audit_failed", action=action, job_id=job_id, error=str(exc))


#: Why an update ended with nothing, when its run kept no sentence of its own.
ALL_FAILED = "Every item of this update failed. An admin can see the details."


def all_failed(ctx: AppContext, view: IngestResultView | EnsureReport) -> JobFailedWithResult:
    """Why the job behind ``view`` fails, when its update stored nothing it
    was asked for: the sentence its run keeps, with the raw error for
    admins (REQ-DATA-ING-21)."""
    with ctx.lake() as lake:
        row = lake.con.execute(
            "SELECT error, error_detail FROM ingest_runs WHERE id = ?", [view.run_id]
        ).fetchone()
    said, raw = row or (None, None)
    failed = JobFailedWithResult(said or ALL_FAILED, view)
    failed.with_detail(raw)
    return failed


_RUN_FIELDS = frozenset(IngestRunView.model_fields) - {"quality"}


#: The plain sentence for a run stored before ``error_detail`` existed: its
#: ``error`` is the raw vendor text, so it moves to the admin detail.
OLD_RUN_ERROR = "Some of this update failed. An admin can see the details."


def _run_view(record: dict[str, Any], *, admin: bool) -> IngestRunView:
    if (
        record.get("error")
        and not record.get("error_detail")
        and record.get("status") in ("error", "partial")
    ):
        record = {**record, "error": OLD_RUN_ERROR, "error_detail": record["error"]}
    view = IngestRunView(
        **{k: v for k, v in record.items() if k in _RUN_FIELDS},
        quality=IngestQualityView.parse(record.get("quality_json")),
    )
    return view if admin else view.model_copy(update={"error_detail": None})


def _owner_actor(owner_id: str | None) -> str:
    return f"user:{owner_id}" if owner_id else SCHEDULER_ACTOR


def _clean(record: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in record.items():
        if v is None or (not isinstance(v, str) and pd.isna(v)):
            out[k] = None
        elif isinstance(v, pd.Timestamp):
            out[k] = v.to_pydatetime()
        else:
            out[k] = v
    return out
