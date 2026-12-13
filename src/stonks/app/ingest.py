"""IngestService — the ``ingest_runs`` ledger and triggering an ingest run
through :class:`IngestPipeline` with the configured data source."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Literal, Self

import pandas as pd
from pydantic import BaseModel, field_validator, model_validator

from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.ownership import sees_all
from stonks.app.pagination import Page
from stonks.auth.principal import Principal
from stonks.core.interval import Interval
from stonks.core.progress import plan, step
from stonks.ingest.key_refusals import KEY_REFUSED_MESSAGE, is_refused
from stonks.ingest.pipeline import IngestPipeline, IngestRunResult
from stonks.ingest.redact import format_exception
from stonks.ingest.sources.registry import (
    DEFAULT_SOURCE_ID,
    SOURCE_IDS,
    SourceConfigError,
    build_source,
)
from stonks.ingest.wiring import build_ingest_pipeline

INGEST_JOB = "ingest"

#: ``borrow``: IBKR's public short stock files into ``borrow_rates`` (the
#: ``ingest_borrow`` job, roadmap 19.14). It reads ``markets``, never
#: ``source`` or ``tickers``. ``options``: end-of-day option chains of
#: ``tickers`` (the underlyings) into the lake; with no tickers, of every
#: held and watched underlying (the ``options_chain_snapshot`` job, ADV3).
IngestKind = Literal["prices", "intraday", "fundamentals", "metadata", "borrow", "options"]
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
    #: Native intraday interval (``intraday`` only), e.g. ``5m``.
    interval: str | None = None
    #: IBKR short stock markets (``borrow`` only), e.g. ``usa``. Empty:
    #: ``[sources.ibkr_borrow] markets``.
    markets: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind == "borrow":
            from stonks.ingest.sources.ibkr_borrow import resolve_markets

            if self.markets:
                self.markets = resolve_markets(self.markets, ())
            return self
        if self.markets:
            raise ValueError("markets is only supported for kind='borrow'")
        if not self.tickers and not self.exchange and self.kind != "options":
            raise ValueError("provide tickers or exchange")
        if self.exchange and self.kind != "prices":
            raise ValueError("exchange discovery is only supported for kind='prices'")
        if self.kind == "intraday" and not self.interval:
            raise ValueError("kind='intraday' requires interval")
        if self.since and self.until and self.since > self.until:
            raise ValueError("since must be on or before until")
        return self


class IngestQualityView(BaseModel):
    """A bar run's quality summary (``ingest_runs.quality_json``,
    REQ-DATA-ING-9): what was checked, set aside and warned about, and which
    tickers a fallback supplier served."""

    bars_checked: int = 0
    bars_quarantined: int = 0
    #: Quarantined bars by reason.
    reasons: dict[str, int] = {}
    #: Quality warnings by code.
    warnings: dict[str, int] = {}
    warned_tickers: list[str] = []
    #: Ticker to the fallback source that supplied it.
    supplied_by: dict[str, str] = {}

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
    started_at: datetime
    finished_at: datetime | None
    tickers_ok: int | None
    tickers_failed: int | None
    status: str | None
    #: A plain sentence anyone can read (REQ-DATA-ING-10).
    error: str | None
    #: The raw vendor error, for admins only (``None`` for everyone else).
    error_detail: str | None = None
    #: Bar runs only: the run's quality summary (REQ-DATA-ING-9).
    quality: IngestQualityView | None = None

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
    #: Bar runs only: the run's quality summary (REQ-DATA-ING-9).
    quality: IngestQualityView | None = None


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


class IngestService:
    def __init__(
        self,
        context: AppContext,
        runner: JobRunner,
        *,
        after_prices: Callable[[], None] | None = None,
    ) -> None:
        self._ctx = context
        self._runner = runner
        #: Called after a daily prices ingest stored bars (the breadth card
        #: measures again in the background, so its next view is warm).
        self._after_prices = after_prices
        # DuckDB write-write conflicts: one lake writer at a time.
        runner.register(INGEST_JOB, self._handle, lock="lake_write", restart="checkpoint")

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

    def submit(self, request: IngestRequest, *, owner_id: str | None = None) -> Job:
        self._validate(request)
        if request.kind != "borrow":
            self._ctx.build_source(request.source)  # fail fast when it isn't configured
        return self._runner.submit(INGEST_JOB, request.model_dump(mode="json"), owner_id=owner_id)

    def run(self, request: IngestRequest, progress: JobContext | None = None) -> IngestResultView:
        self._validate(request)
        if request.kind == "borrow":
            return self._run_borrow(request)
        if request.kind == "options":
            return self._run_options(request)
        source = self._ctx.build_source(request.source)
        cursor = _IngestCursor.of(progress.resume if progress is not None else None)
        with self._ctx.lake() as lake:
            pipeline = build_ingest_pipeline(self._ctx.settings, source, lake)
            tickers = list(request.tickers)
            if cursor is not None:
                # Parked for a restart: only the tickers it had not fetched.
                tickers = list(cursor.tickers_left)
            elif not tickers and request.exchange:
                plan([("list", "Listing tickers", 1), ("fetch", "Fetching", 9)])
                with step("list", "Listing tickers", weight=1) as listing:
                    tickers = source.list_tickers(request.exchange)
                    listing.detail(f"{len(tickers)} tickers on {request.exchange}")
            done = cursor or _IngestCursor(tickers_left=[])
            if progress is None:
                # the pipeline reports "Fetching", one ticker at a time
                view = _view(self._dispatch(pipeline, request, tickers), done)
            else:
                # A safe point between batches: a drain for a restart parks
                # the job here with the tickers left (REQ-OPS-CD-48).
                result: IngestRunResult | None = None
                for start in range(0, len(tickers), CHECKPOINT_BATCH):
                    if start:
                        rest = tickers[start:]
                        progress.check_park(
                            lambda rest=rest, done=done: done.left(rest).model_dump()
                        )
                    result = self._dispatch(
                        pipeline, request, tickers[start : start + CHECKPOINT_BATCH]
                    )
                    done = done.add(result)
                if result is None:
                    result = self._dispatch(pipeline, request, [])
                    done = done.add(result)
                view = _view(result, done)
        if request.kind == "prices" and view.tickers_ok and self._after_prices is not None:
            self._after_prices()
        return view

    def _run_borrow(self, request: IngestRequest) -> IngestResultView:
        from stonks.ingest.sources.ibkr_borrow import IbkrBorrowDataSource, resolve_markets

        cfg = self._ctx.settings.sources.ibkr_borrow
        markets = resolve_markets(request.markets, cfg.markets)
        source = IbkrBorrowDataSource.from_config(cfg)
        with self._ctx.lake() as lake:
            result = build_ingest_pipeline(self._ctx.settings, source, lake).run_borrow_rates(
                markets
            )
        return IngestResultView(
            run_id=result.run_id,
            kind=result.kind,
            status=result.status,
            tickers_ok=result.tickers_ok,
            tickers_failed=result.tickers_failed,
        )

    def _run_options(self, request: IngestRequest) -> IngestResultView:
        """End-of-day option chains (forward only, ADV2) of the named
        underlyings, or of every held and watched one (ADV3). One
        ``ingest_runs`` row with the underlyings that loaded and failed."""
        from stonks.options.ingest import ingest_option_quotes
        from stonks.options.snapshot import snapshot_underlyings

        tickers = list(request.tickers)
        if not tickers:
            with self._ctx.state() as state:
                tickers = snapshot_underlyings(state)
        source = self._ctx.build_source(request.source)
        with self._ctx.lake() as lake:
            if not tickers:
                run_id = lake.open_ingest_run(source.source_id, "options")
                lake.close_ingest_run(run_id, 0, 0, "ok")
                return IngestResultView(
                    run_id=run_id, kind="options", status="ok", tickers_ok=0, tickers_failed=0
                )
            result = ingest_option_quotes(
                source,
                lake,
                tickers,
                since=request.since,
                until=request.until,
                max_expiry_days=365,
                strike_band=0.3,
            )
        return IngestResultView(
            run_id=result.run_id,
            kind="options",
            status=result.status,
            tickers_ok=len(result.ok),
            tickers_failed=len(result.failed),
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
                )
            )
        return out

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
        return pipeline.run_metadata(tickers)

    def _validate(self, req: IngestRequest) -> None:
        if req.interval is not None:
            try:
                Interval.parse(req.interval)
            except (ValueError, TypeError) as exc:
                raise ValidationError(f"invalid interval {req.interval!r}: {exc}") from None

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> IngestResultView:
        return self.run(IngestRequest.model_validate(params), progress=ctx)


#: Tickers per pipeline run when an ingest runs as a job: between two
#: batches the job can park for a restart and resume with the rest.
CHECKPOINT_BATCH = 200


class _IngestCursor(BaseModel):
    """Where a parked ingest stopped: the tickers still to fetch and the
    counts of the batches already stored."""

    tickers_left: list[str]
    tickers_ok: int = 0
    tickers_failed: int = 0
    run_ids: list[int] = []

    @classmethod
    def of(cls, data: Any) -> _IngestCursor | None:
        if not isinstance(data, dict):
            return None
        try:
            return cls.model_validate(data)
        except Exception:
            return None

    def left(self, tickers: list[str]) -> _IngestCursor:
        return self.model_copy(update={"tickers_left": list(tickers)})

    def add(self, result: IngestRunResult) -> _IngestCursor:
        return self.model_copy(
            update={
                "tickers_ok": self.tickers_ok + result.tickers_ok,
                "tickers_failed": self.tickers_failed + result.tickers_failed,
                "run_ids": [*self.run_ids, result.run_id],
            }
        )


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


def _view(result: IngestRunResult, done: _IngestCursor) -> IngestResultView:
    """One answer for the whole job: the last run's id and status, the
    counts of every batch (a resumed job includes the batches before)."""
    ok = done.tickers_ok if done.run_ids else result.tickers_ok
    failed = done.tickers_failed if done.run_ids else result.tickers_failed
    return IngestResultView(
        run_id=result.run_id,
        kind=result.kind,
        status=result.status,
        tickers_ok=ok,
        tickers_failed=failed,
        quality=IngestQualityView.parse(result.quality),
    )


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
