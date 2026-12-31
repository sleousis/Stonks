"""The ingest kinds that are not "one source, a list of tickers".

Each is one function here, named in :data:`RUNS`. :class:`IngestRuns` runs
them like the rest: in the app as a job (``POST /api/ingest/runs``), and in
a shell command when no app holds the lake (REQ-API-CLI-10)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from stonks.app.errors import ValidationError
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.ingest.pipeline import IngestPipeline, IngestRunResult
from stonks.ingest.wiring import build_ingest_pipeline

if TYPE_CHECKING:
    from stonks.app.context import AppContext
    from stonks.app.ingest import IngestRequest
    from stonks.store.lake import DuckDBLake

#: ``ingest_runs.source`` of work that reads the lake itself.
LAKE_SOURCE = "lake"


def _nobody(*_told: Any) -> None:
    pass


@dataclass(frozen=True)
class IngestTold:
    """What a run says as it goes, for a shell command to print. A job says
    nothing here: its progress and its ``ingest_runs`` rows show it."""

    #: The part that starts now.
    step: Callable[[str], None] = _nobody
    #: One finished ``ingest_runs`` row (an ``IngestRunResult`` or an
    #: ``OptionIngestResult``).
    result: Callable[[Any], None] = _nobody
    #: A part that failed while the rest goes on.
    problem: Callable[[str], None] = _nobody
    #: Bars derived for one ticker: ticker, from, to, new rows.
    derived: Callable[[str, Interval, Interval, int], None] = _nobody
    #: The flags per check of a statement audit.
    audited: Callable[[dict[str, int]], None] = _nobody


def audit_statements_of(
    ctx: AppContext, lake: DuckDBLake, tickers: list[str] | None
) -> dict[str, int]:
    """Check the statements of ``tickers`` (``None``: all of them) at the
    ``[audit]`` tolerances and store the flags. The flags per check."""
    from stonks.store.audit import audit_statements, build_checks

    checks = build_checks(ctx.settings.audit.tolerances())
    return dict(audit_statements(lake, tickers, checks=checks).counts)


def _source_pipeline(ctx: AppContext, request: IngestRequest, lake: DuckDBLake) -> IngestPipeline:
    return build_ingest_pipeline(ctx.settings, ctx.build_source(request.source), lake)


def _edgar_pipeline(ctx: AppContext, lake: DuckDBLake) -> IngestPipeline:
    from stonks.ingest.sec_match import delisted_us_ciks
    from stonks.ingest.sources.base import DataSourceError
    from stonks.ingest.sources.edgar import EdgarDataSource

    try:
        source = EdgarDataSource.from_config(ctx.settings.sources.edgar)
    except DataSourceError as exc:
        raise ValidationError(str(exc)) from None
    # delisted names by their stored SEC number (REQ-LEAD-HIST-11)
    source.use_ciks(delisted_us_ciks(lake))
    return build_ingest_pipeline(ctx.settings, source, lake)


def _lake_run(lake: DuckDBLake, kind: str, ok: int, failed: int) -> IngestRunResult:
    """One closed ``ingest_runs`` row for work inside the lake."""
    status = "ok" if not failed else "partial" if ok else "error"
    run_id = lake.open_ingest_run(LAKE_SOURCE, kind)
    lake.close_ingest_run(run_id, ok, failed, status)
    return IngestRunResult(
        run_id=run_id, kind=kind, status=status, tickers_ok=ok, tickers_failed=failed
    )


def _macro(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    from stonks.ingest.sources.eodhd import EODHD_DEFAULT_MACRO_INDICATOR, EODHD_MACRO_INDICATORS

    wanted = request.indicators or [EODHD_DEFAULT_MACRO_INDICATOR]
    if wanted == ["all"]:
        wanted = list(EODHD_MACRO_INDICATORS)
    return _source_pipeline(ctx, request, lake).run_macro_indicators(
        countries=request.countries, indicators=wanted
    )


def _tvl(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    from stonks.ingest.sources.defillama import normalize_chain

    chains = [normalize_chain(c) for c in request.chains]
    return _source_pipeline(ctx, request, lake).run_defi_tvl(chains, since=request.since)


def _fx(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    from stonks.ingest.fx import parse_pairs

    pipeline = _source_pipeline(ctx, request, lake)
    if request.pairs:
        pairs = parse_pairs(",".join(request.pairs))
        return pipeline.run_fx_rates(pairs, since=request.since, until=request.until)
    # Found here, inside the job, so its parameters never name what people
    # hold (REQ-BOOKS-FX-6).
    from stonks.fx.needs import needed_conversions, pairs_to_load

    with ctx.state() as state:
        starts = pairs_to_load(
            lake, needed_conversions(state, lake, today=SYSTEM_CLOCK.now().date())
        )
    # a first day asked for wins over each pair's own
    return pipeline.run_fx_rates(
        list(starts),
        since=request.since,
        until=request.until,
        starts=None if request.since else starts,
    )


def _filings(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    return _edgar_pipeline(ctx, lake).run_filings(
        request.tickers,
        since=request.since,
        until=request.until,
        forms=list(ctx.settings.sources.edgar.forms) or None,
    )


def _insiders(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    return _edgar_pipeline(ctx, lake).run_insider_filings(
        request.tickers, since=request.since, until=request.until
    )


def _holdings(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    return _edgar_pipeline(ctx, lake).run_institutional_holdings(
        request.filers, since=request.since, until=request.until
    )


def _facts(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    return _edgar_pipeline(ctx, lake).run_filed_facts(request.tickers)


def _europe(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    """The yearly figures of the named EU and UK companies, or of every one
    whose LEI the lake knows (REQ-LEAD-HIST-14). The European format starts
    with years that ended in 2020."""
    from stonks.ingest.sources.european_filings import EuropeanFilingsSource
    from stonks.store.european_facts import leis_of

    leis = leis_of(lake, request.tickers or None)
    if not request.tickers:  # a US company files with the SEC
        leis = {k: v for k, v in leis.items() if not all(t.endswith(".US") for t in v)}
    if not leis:
        raise ValidationError(
            "none of these companies has an LEI in the lake: run stonks ingest metadata first"
        )
    source: Any = EuropeanFilingsSource.from_config(ctx.settings.sources.european_filings)
    first = max(2020, request.since.year if request.since else 2020)
    years = range(first, SYSTEM_CLOCK.now().year + 1)
    return build_ingest_pipeline(ctx.settings, source, lake).run_european_facts(
        sorted(leis), list(years)
    )


def _aggregate(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    source = Interval.parse(request.interval or "")
    target = Interval.parse(request.target_interval or "")
    for ticker in request.tickers:
        told.derived(ticker, source, target, lake.aggregate_bars(ticker, source, target))
    return _lake_run(lake, "aggregate", len(request.tickers), 0)


def _all_intervals(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    from stonks.ingest.derive import ingest_all_intervals

    failures: list[str] = []

    def failed_part(line: str) -> None:
        failures.append(line)
        told.problem(line)

    results = ingest_all_intervals(
        _source_pipeline(ctx, request, lake),
        lake,
        request.tickers,
        since=request.since,
        until=request.until,
        intraday_since=request.intraday_since,
        on_step=told.step,
        on_result=told.result,
        on_failure=failed_part,
    )
    failed = sum(r.tickers_failed for r in results) + len(failures)
    return _lake_run(lake, "all_intervals", sum(r.tickers_ok for r in results), failed)


def _statement_audit(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    told.audited(audit_statements_of(ctx, lake, request.tickers or None))
    return _lake_run(lake, "statement_audit", len(request.tickers), 0)


def _stream_final(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    """The vendor's final minutes for the days the stream wrote
    (REQ-LEAD-LIVE-11), one closing row that adds up the runs it made."""
    from stonks.streaming.final_bars import finalize

    results = finalize(_source_pipeline(ctx, request, lake), lake, SYSTEM_CLOCK.now())
    ok = sum(r.tickers_ok for r in results)
    return _lake_run(lake, "stream_final", ok, sum(r.tickers_failed for r in results))


def _estimates(
    ctx: AppContext, request: IngestRequest, lake: DuckDBLake, told: IngestTold
) -> IngestRunResult:
    """Analyst estimates of ``tickers``, or of the index stocks due this
    week within the day's calls (REQ-LEAD-HIST-6)."""
    from stonks.ingest.estimates_refresh import run_estimates_refresh

    source = ctx.build_source(request.source)
    result, _ = run_estimates_refresh(
        build_ingest_pipeline(ctx.settings, source, lake),
        source,
        lake,
        ctx.settings.ingest.estimates,
        now=SYSTEM_CLOCK.now().replace(tzinfo=None),
        tickers=request.tickers,
    )
    return result


RUNS: dict[str, Callable[[AppContext, IngestRequest, DuckDBLake, IngestTold], IngestRunResult]] = {
    "macro": _macro,
    "tvl": _tvl,
    "fx": _fx,
    "filings": _filings,
    "insiders": _insiders,
    "holdings": _holdings,
    "facts": _facts,
    "europe": _europe,
    "aggregate": _aggregate,
    "all_intervals": _all_intervals,
    "statement_audit": _statement_audit,
    "stream_final": _stream_final,
    "estimates": _estimates,
}

#: The list each kind cannot do without.
NEEDS: dict[str, str] = {
    "macro": "countries",
    "tvl": "chains",
    "filings": "tickers",
    "insiders": "tickers",
    "holdings": "filers",
    "facts": "tickers",
    "aggregate": "tickers",
    "all_intervals": "tickers",
}

#: Kinds that fetch from ``request.source``. The rest read EDGAR or the lake.
USES_SOURCE = frozenset({"macro", "tvl", "fx", "all_intervals", "stream_final", "estimates"})


def check(request: IngestRequest) -> None:
    """Raise ``ValueError`` when a request of one of these kinds lacks what
    it needs, so a wrong request fails before it is queued."""
    needed = NEEDS.get(request.kind)
    if needed is not None and not getattr(request, needed):
        raise ValueError(f"kind={request.kind!r} requires {needed}")
    if request.kind == "tvl" and "source" not in request.model_fields_set:
        request.source = "defillama"
    if request.kind == "macro":
        bad = [c for c in request.countries if len(c) != 3 or not (c.isascii() and c.isalpha())]
        if bad:
            raise ValueError(f"countries are ISO 3166-1 alpha-3 codes (e.g. USA), got {bad}")
        request.countries = [c.upper() for c in request.countries]
    if request.kind == "fx":
        from stonks.ingest.fx import parse_pairs

        parse_pairs(",".join(request.pairs))
    if request.kind == "holdings" and not all(f.isdigit() for f in request.filers):
        raise ValueError("a filer is a numeric CIK")
    if request.kind == "aggregate":
        if not request.interval or not request.target_interval:
            raise ValueError("kind='aggregate' requires interval and target_interval")
        source, target = Interval.parse(request.interval), Interval.parse(request.target_interval)
        if target.seconds <= source.seconds:
            raise ValueError(
                f"target interval {target.code} must be coarser than source {source.code}"
            )
