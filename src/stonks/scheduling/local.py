"""The ``local`` backend: jobs run in the scheduler's own process and open
the stores themselves, like the CLI commands do.

For single-user setups where nothing else holds the lake (no ``stonks
serve``). With the API running, use the ``api`` backend instead: DuckDB
allows one writing process per lake file.

The actions call the same services as the CLI:

- ``ingest_prices``: ``IngestPipeline.run_prices`` for the universe over
  the last ``lookback_days`` up to the fire's date;
- ``ingest_metadata``: ``IngestPipeline.run_metadata`` for the universe
  (splits and dividends the tick applies);
- ``tick``: ``run_tick`` through ``build_tick_runtime`` for the fire's date;
- ``health``: ``run_health`` (checks plus the operational halt), alerting
  when unhealthy;
- ``report``: the static HTML report written to ``out``;
- ``backup``: ``run_configured_backup`` (``[backup]`` target and retention);
- ``offsite_backup``: the newest backup, encrypted, to ``[backup.offsite]``;
- ``sample_check``: the monthly sampled check of stored history against a
  second source, both match rates stored, an alert under the gates;
- ``restore_drill``: the monthly restore drill from that bucket, else from
  the newest local backup.
- ``speed_check``: the weekly read timings on the newest read-only lake
  snapshot (REQ-OPS-PERF-13), skipped while there is none.
- ``price_alerts``: every person's price alert rules checked against the
  latest closes (roadmap 20.2);
- ``plans``: every due regular investing plan date: deposits and buys on
  simulated portfolios, reminder lists and their messages.
- ``futures_roll``: every paper futures book marked on the day's closes, and
  what is due rolled or closed (REQ-LEAD-FUT-4);
- ``screen_alerts``: every due saved-screen alert run on the day's data,
  names that newly match sent to their owner (roadmap 23.17);
- ``connections_sync``: every due broker connection synced as
  ``service:scheduler`` (state DB only, so every backend runs it here);
- ``broker_health``: probes each IB Gateway, stores its status, alerts and
  pauses auto after a long outage (roadmap 19.4, state DB only);
- ``ibkr_reauth_reminder``: the Sunday push to approve the IBKR login;
- ``api_housekeeping``: deletes finished jobs past ``[api]
  job_retention_days`` and old idempotency answers, and tells people about
  API tokens that expire within 7 days (state DB only);
- ``notification_digest``: queues the daily summaries whose local time has
  passed (REQ-NOTIF-PREF-12, state DB only);
- ``model_retrain``: refits strategies that learn from data into
  candidate versions (roadmap 22.6);
- ``trial_reruns``: the weekly rerun of each strategy on trial over its
  days on trial (REQ-LEAD-GAP-9);
- ``live_reconcile``: the reconciliation check (``params.kind``: ``sod``
  or ``eod``) of every portfolio listed on an IB Gateway (roadmap 19.5);
- ``live_stops``: protective stops for the entries the opening auction
  filled, at every live book that turns them on (roadmap 19.10);
- ``stop_watch``: an alert for a filled real-money entry that still has no
  confirmed stop after an hour (REQ-EXEC-DOWN-4, state DB only);
- ``live_margin``: the margin cushion of every margin account listed on
  an IB Gateway, with an alert when it is thin (roadmap 19.13);
- ``algo_slices``: sends the due child slices of the parent orders Stonks
  works itself (TWAP and VWAP at a broker without them, roadmap 23.16).

``ingest_prices`` and ``tick`` are skipped when no instrument in the
universe trades on the fire's date (asset classes read from the lake).
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.logging import get_logger
from stonks.scheduling.jobs import (
    OUTAGE_DETAIL,
    ActionRegistry,
    JobExecutor,
    JobOutcome,
    MembersResolver,
    RunContext,
    borrow_markets,
    cleanup_outcome,
    closed_day_outcome,
    ensure_window,
    estimates_body,
    fund_lists_body,
    fx_body,
    ingest_universe,
    job_is_scoped,
    job_universe,
    metadata_outcome,
    metadata_request,
    no_estimates,
    no_fund_lists,
    no_gateways,
    options_snapshot_body,
    own_list_names,
    price_source,
    retention_outcome,
    retrain_body,
    retrain_outcome,
    stream_final_body,
    stream_off,
    universes_outcome,
)

_log = get_logger("stonks.scheduling.local")

LOCAL_ACTIONS = ActionRegistry("local")
register_action = LOCAL_ACTIONS.register


class LocalExecutor(JobExecutor):
    backend = "local"
    #: Its actions write the lake from this process with nothing else to
    #: serialize them, so the lanes take turns on one thread.
    concurrent_lanes = False

    def actions(self) -> set[str]:
        return set(LOCAL_ACTIONS.names())

    def execute(self, ctx: RunContext) -> JobOutcome:
        return LOCAL_ACTIONS.get(ctx.spec.action)(ctx)

    def recover(self, settings: Any) -> None:
        """Ticks run in this process: a tick row left ``running`` belongs to
        a scheduler that died, so it is closed as interrupted (TO-06)."""
        from stonks.production.tick import recover_interrupted_ticks
        from stonks.store.state import SqliteState

        if settings is None:
            return
        state = SqliteState(settings.state.path)
        try:
            recover_interrupted_ticks(state)
        finally:
            state.close()


def lake_members(ctx: RunContext) -> MembersResolver:
    """Reads a stored universe's members on a day from the lake."""

    def members(universe_id: str, day: Any) -> list[str]:
        from stonks.production.universe import production_tickers
        from stonks.store.lake import DuckDBLake

        with DuckDBLake(ctx.settings.lake.path) as lake:
            return production_tickers(lake, universe_id, day)

    return members


def build_source(source_id: str, sources: Any) -> Any:
    """Indirection so tests can swap in a fake source."""
    from stonks.ingest.sources.registry import build_source as _build

    return _build(source_id, sources)


@register_action("ingest_prices")
def ingest_prices_action(ctx: RunContext) -> JobOutcome:
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.store.lake import DuckDBLake

    universe = ingest_universe(ctx, lake_members(ctx), watched=True)
    if not universe:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    lookback = int(ctx.params.get("lookback_days", 7))
    source = build_source(price_source(ctx), ctx.settings.sources)
    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        closed = closed_day_outcome(ctx, universe, lake.get_asset_classes(universe))
        if closed is not None:
            return closed
        result = build_ingest_pipeline(
            ctx.settings, source, lake, source_factory=build_source
        ).run_prices(
            universe,
            since=ctx.fire.as_of - timedelta(days=lookback),
            until=ctx.fire.as_of,
        )
    detail = {
        "ingest_run_id": result.run_id,
        "ingest_status": result.status,
        "tickers_ok": result.tickers_ok,
        "tickers_failed": result.tickers_failed,
        **(OUTAGE_DETAIL if result.outage else {}),
    }
    return JobOutcome("failed" if result.status == "error" else "succeeded", detail)


@register_action("ingest_metadata")
def ingest_metadata_action(ctx: RunContext) -> JobOutcome:
    """Metadata for the universe and every held ticker: splits and dividends
    among it, which the tick applies to held positions (TO-05)."""
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.store.lake import DuckDBLake

    universe = ingest_universe(ctx, lake_members(ctx))
    if not universe:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    request = metadata_request(ctx, universe)
    source = build_source(request["source"], ctx.settings.sources)
    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        closed = closed_day_outcome(ctx, universe, lake.get_asset_classes(universe))
        if closed is not None:
            return closed
        result = build_ingest_pipeline(
            ctx.settings, source, lake, source_factory=build_source
        ).run_metadata(request["tickers"], request["parts"])
    detail = {
        "ingest_run_id": result.run_id,
        "ingest_status": result.status,
        "tickers_ok": result.tickers_ok,
        "tickers_failed": result.tickers_failed,
        **(OUTAGE_DETAIL if result.outage else {}),
    }
    outcome = JobOutcome("failed" if result.status == "error" else "succeeded", detail)
    return metadata_outcome(ctx, outcome, result.events_unread)


@register_action("estimates_refresh")
def estimates_refresh_action(ctx: RunContext) -> JobOutcome:
    """The analyst estimates of the index stocks due this week
    (REQ-LEAD-HIST-6). Skipped while none is due."""
    from stonks.core.clock import SYSTEM_CLOCK
    from stonks.ingest.estimates_refresh import run_estimates_refresh
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.store.lake import DuckDBLake

    body = estimates_body(ctx)
    if body is None:
        return no_estimates()
    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        source = build_source(body["source"], ctx.settings.sources)
        result, plan = run_estimates_refresh(
            build_ingest_pipeline(ctx.settings, source, lake),
            source,
            lake,
            ctx.settings.ingest.estimates,
            now=SYSTEM_CLOCK.now().replace(tzinfo=None),
        )
    detail = {
        "ingest_run_id": result.run_id,
        "ingest_status": result.status,
        "tickers_ok": result.tickers_ok,
        "tickers_failed": result.tickers_failed,
        **({"plan": plan.to_dict()} if plan is not None else {}),
    }
    return JobOutcome("failed" if result.status == "error" else "succeeded", detail)


@register_action("ingest_funds")
def ingest_funds_action(ctx: RunContext) -> JobOutcome:
    """The holdings list of every fund held in any portfolio into
    ``fund_holdings`` (REQ-BOOKS-LT-8). Skipped while no fund is held."""
    from stonks.funds.held import held_funds
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    body = fund_lists_body(ctx)
    if body is None:
        return no_fund_lists()
    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        state = SqliteState(ctx.settings.state.path)
        try:
            funds = held_funds(state, lake)
        finally:
            state.close()
        if not funds:
            return JobOutcome("skipped", {"reason": "no_held_funds"})
        source = build_source(body["source"], ctx.settings.sources)
        result = build_ingest_pipeline(ctx.settings, source, lake).run_fund_holdings(funds)
    detail = {
        "ingest_run_id": result.run_id,
        "ingest_status": result.status,
        "tickers_ok": result.tickers_ok,
        "tickers_failed": result.tickers_failed,
    }
    return JobOutcome("failed" if result.status == "error" else "succeeded", detail)


@register_action("ingest_fx")
def ingest_fx_action(ctx: RunContext) -> JobOutcome:
    """The exchange rates the portfolios need into ``fx_rates``
    (REQ-BOOKS-FX-6). Skipped while every holding is in its portfolio's
    base currency."""
    from stonks.fx.needs import needed_conversions, pairs_to_load
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        state = SqliteState(ctx.settings.state.path)
        try:
            needed = needed_conversions(state, lake, today=ctx.now.astimezone(UTC).date())
        finally:
            state.close()
        starts = pairs_to_load(lake, needed)
        if not starts:
            return JobOutcome("skipped", {"reason": "no_pairs_needed"})
        source = build_source(fx_body(ctx)["source"], ctx.settings.sources)
        result = build_ingest_pipeline(ctx.settings, source, lake).run_fx_rates(
            list(starts), starts=starts
        )
    detail = {
        "ingest_run_id": result.run_id,
        "ingest_status": result.status,
        "tickers_ok": result.tickers_ok,
        "tickers_failed": result.tickers_failed,
    }
    return JobOutcome("failed" if result.status == "error" else "succeeded", detail)


@register_action("ingest_borrow")
def ingest_borrow_action(ctx: RunContext) -> JobOutcome:
    """IBKR's short stock files into ``borrow_rates`` (``stonks ingest
    borrow``, roadmap 19.14). Skipped while no IB Gateway is configured."""
    from stonks.ingest.sources.ibkr_borrow import IbkrBorrowDataSource
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.store.lake import DuckDBLake

    markets = borrow_markets(ctx)
    if markets is None:
        return no_gateways()
    source = IbkrBorrowDataSource.from_config(ctx.settings.sources.ibkr_borrow)
    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        result = build_ingest_pipeline(ctx.settings, source, lake).run_borrow_rates(markets)
    detail = {
        "ingest_run_id": result.run_id,
        "ingest_status": result.status,
        "tickers_ok": result.tickers_ok,
        "tickers_failed": result.tickers_failed,
    }
    return JobOutcome("failed" if result.status == "error" else "succeeded", detail)


@register_action("stream_final")
def stream_final_action(ctx: RunContext) -> JobOutcome:
    """The vendor's final minutes for the days the stream wrote
    (REQ-LEAD-LIVE-11), in this process."""
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.store.lake import DuckDBLake
    from stonks.streaming.final_bars import finalize

    body = stream_final_body(ctx)
    if body is None:
        return stream_off()
    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        source = build_source(body["source"], ctx.settings.sources)
        results = finalize(build_ingest_pipeline(ctx.settings, source, lake), lake, ctx.now)
    ok = sum(r.tickers_ok for r in results)
    failed = sum(r.tickers_failed for r in results)
    detail = {"tickers_ok": ok, "tickers_failed": failed}
    return JobOutcome("failed" if failed and not ok else "succeeded", detail)


@register_action("options_chain_snapshot")
def options_chain_snapshot_action(ctx: RunContext) -> JobOutcome:
    """The day's option chains of every held and watched underlying (ADV3),
    in this process. Forward only (ADV2)."""
    from stonks.app.ingest import IngestRequest
    from stonks.options.ingest import ingest_option_quotes
    from stonks.options.snapshot import snapshot_underlyings
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    request = IngestRequest.model_validate(options_snapshot_body(ctx))
    tickers = list(request.tickers)
    if not tickers:
        with SqliteState(ctx.settings.state.path) as state:
            tickers = snapshot_underlyings(state)
    if not tickers:
        return JobOutcome("skipped", {"reason": "no_underlyings"})
    source = build_source(request.source, ctx.settings.sources)
    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        result = ingest_option_quotes(
            source,
            lake,
            tickers,
            since=request.since,
            until=request.until,
            max_expiry_days=365,
            strike_band=0.3,
        )
    detail = {
        "ingest_run_id": result.run_id,
        "ingest_status": result.status,
        "tickers_ok": len(result.ok),
        "tickers_failed": len(result.failed),
    }
    return JobOutcome("failed" if result.status == "error" else "succeeded", detail)


@register_action("tick")
def tick_action(ctx: RunContext) -> JobOutcome:
    from stonks.production.settings_builder import build_tick_runtime
    from stonks.production.tick import BackdatedTickError, run_tick
    from stonks.production.tick_failures import tick_row_added, tick_row_count
    from stonks.production.tick_lock import TickRunningError
    from stonks.registry.store import StrategyRegistry
    from stonks.scheduling.calendar import bars_due
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    universe = job_universe(ctx, lake_members(ctx))
    # strategies that choose from a stored universe bring its names (FLOW20)
    names = list(dict.fromkeys([*universe, *own_list_names(ctx, lake_members(ctx))]))
    if not names:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    settings = ctx.settings
    state = SqliteState(settings.state.path)
    try:
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        with DuckDBLake(settings.lake.path) as lake:
            closed = closed_day_outcome(ctx, names, lake.get_asset_classes(names))
            if closed is not None:
                return closed
            runtime = build_tick_runtime(
                settings,
                universe,
                scoped=job_is_scoped(ctx),
                bars_due=bars_due(names, lake.get_asset_classes(names), ctx.fire.scheduled_for),
            )
            dry_run = bool(ctx.params.get("dry_run", False))
            # built before the tick starts: its failure was not alerted yet,
            # so it propagates and the scheduler alerts
            plan = runtime.plan_for(state, dry_run=dry_run)
            rows_before = tick_row_count(state)
            try:
                result = run_tick(
                    state=state,
                    lake=lake,
                    registry=registry,
                    settings=runtime.settings,
                    as_of=ctx.fire.as_of,
                    dry_run=dry_run,
                    notifier=runtime.notifier,
                    broker_factory=runtime.broker_factory,
                    plan=plan,
                )
            except BackdatedTickError as exc:
                return JobOutcome("skipped", {"reason": "backdated", "error": str(exc)})
            except TickRunningError as exc:
                # REQ-PORT-TICK-9: another process runs a tick; the message names it
                return JobOutcome("skipped", {"reason": "tick_running", "error": str(exc)})
            except Exception as exc:
                # Past its row insert, run_tick closed the row as error and
                # alerted. Before it (a locked database) nobody did.
                return JobOutcome(
                    "failed",
                    {"error": f"{type(exc).__name__}: {exc}"},
                    alerted=tick_row_added(state, rows_before),
                )
    finally:
        state.close()
    detail = {
        "tick_id": result.tick_id,
        "tick_status": result.status,
        "orders_placed": result.orders_placed,
        "fills": result.fills,
    }
    return JobOutcome("failed" if result.status == "error" else "succeeded", detail)


@register_action("health")
def health_action(ctx: RunContext) -> JobOutcome:
    from contextlib import nullcontext

    from stonks.production.halts import run_health
    from stonks.store.lake_open import open_or_problem
    from stonks.store.state import SqliteState

    settings = ctx.settings
    state = SqliteState(settings.state.path)
    try:
        lake, problem = open_or_problem(settings.lake.path)
        with lake or nullcontext():
            report = run_health(
                state,
                lake,
                job_universe(ctx, _open_lake_members(lake)) if lake is not None else [],
                settings.production.health,
                now=ctx.now,
                settings=settings,
                lake_problem=problem,
            )
    finally:
        state.close()
    return health_outcome(ctx, report)


def record_timestamps_outcome(settings: Any) -> JobOutcome:
    """One pass of the outside timestamps on the state file of
    ``settings``, shared by every backend. A failed stamp is shown on the
    record and retried, so the job itself still succeeds."""
    from stonks.records.timestamps import run_record_timestamps
    from stonks.store.state import SqliteState

    state = SqliteState(settings.state.path)
    try:
        out = run_record_timestamps(state, settings.records.timestamps)
    finally:
        state.close()
    if out.get("skipped"):
        return JobOutcome("skipped", {"reason": out["reason"]})
    return JobOutcome("succeeded", out)


def record_updates_outcome(view: Mapping[str, Any]) -> JobOutcome:
    """A ``RecordUpdatesView`` as JSON onto the run's outcome. A record that
    could not be written fails the run, so somebody hears of it."""
    detail = {k: view.get(k) for k in ("updated", "failed", "taken_down", "waiting")}
    if view.get("failed"):
        return JobOutcome("failed", {**detail, "error": "a public record could not be updated"})
    if view.get("reason"):
        return JobOutcome("skipped", {**detail, "reason": view["reason"]})
    if not any(detail.values()):
        return JobOutcome("skipped", {"reason": "no record is public"})
    return JobOutcome("succeeded", detail)


def exchange_checks_outcome(settings: Any, now: datetime) -> JobOutcome:
    """One pass over the connected crypto exchanges (REQ-LEAD-COIN-7, -9)
    on the state file of ``settings``, shared by every backend. A key or a
    register nobody could read is in the outcome and alerts by itself."""
    from stonks.connections.exchange_checks import run_exchange_checks
    from stonks.connections.settings import ConnectionsConfig
    from stonks.core.clock import FixedClock
    from stonks.store.state import SqliteState

    state = SqliteState(settings.state.path)
    try:
        out = run_exchange_checks(state, ConnectionsConfig.load(), clock=FixedClock(now))
    finally:
        state.close()
    if out.get("skipped"):
        return JobOutcome("skipped", {"reason": out["reason"]})
    return JobOutcome("succeeded", out)


def health_outcome(ctx: RunContext, report: Any) -> JobOutcome:
    """``succeeded`` or ``failed``. The health alert goes out only when the
    failing checks changed, once a day while they stay, and once more when
    they clear (:func:`~stonks.production.health.notify_health_change`), so
    a failed run is ``alerted`` even when it stayed quiet."""
    _notify_health_change(ctx, report)
    if report.healthy:
        return JobOutcome("succeeded", {"checks": len(report.checks)})
    return JobOutcome("failed", {"failed_checks": [c.name for c in report.failures]}, alerted=True)


def _notify_health_change(ctx: RunContext, report: Any) -> None:
    """The alert memory lives in the state DB. A missing DB (or one that
    can't open) alerts on every failure instead."""
    from stonks.production.health import notify_health_change
    from stonks.store.state import SqliteState

    path = Path(ctx.settings.state.path)
    state = None
    if path.exists():
        try:
            state = SqliteState(path)
        except Exception as exc:
            _log.warning("health.alert_state_unavailable", error=str(exc))
    try:
        notify_health_change(report, ctx.notifier, state)
    finally:
        if state is not None:
            state.close()


@register_action("report")
def report_action(ctx: RunContext) -> JobOutcome:
    """Reads the state DB only, so every backend runs it in-process."""
    from stonks.registry.store import StrategyRegistry
    from stonks.reporting import build_report, render_html
    from stonks.store.state import SqliteState

    settings = ctx.settings
    out = Path(
        ctx.params.get("out") or Path(settings.state.path).parent / "reports" / "latest.html"
    )
    state = SqliteState(settings.state.path)
    try:
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        data = build_report(
            state,
            registry,
            settings.golive,
            now=ctx.now,
            production_universe=settings.production.universe,
        )
    finally:
        state.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(data), encoding="utf-8")
    return JobOutcome("succeeded", {"out": str(out)})


@register_action("backup")
def backup_action(ctx: RunContext) -> JobOutcome:
    """Opens the lake read-only for the copy: only while no other process
    holds it (with ``stonks serve`` running, the ``api`` and ``in_process``
    backends back up inside the server instead)."""
    from stonks.ops.backup import configured_target, run_configured_backup, sweep_deleted

    result = run_configured_backup(ctx.settings, now=ctx.now)
    sweep_deleted(configured_target(ctx.settings).root)  # `run-now` ends after this
    return JobOutcome("succeeded", {"backup_id": result.ref.id, "pruned": result.pruned})


@register_action("offsite_backup")
def offsite_backup_action(ctx: RunContext) -> JobOutcome:
    """Sends the newest local backup, encrypted, to ``[backup.offsite]``
    and prunes the bucket (REQ-OPS-BAK-13). Reads backup files only, so
    every backend runs it here."""
    from stonks.ops.offsite.service import OffsiteError, push_offsite

    if not ctx.settings.backup.offsite.enabled:
        return JobOutcome("skipped", {"reason": "offsite_off"})
    try:
        result = push_offsite(ctx.settings, now=ctx.now)
    except OffsiteError as exc:
        return JobOutcome("failed", {"error": str(exc)})
    return JobOutcome(
        "succeeded",
        {"backup_id": result.backup_id, "uploaded": result.uploaded, "pruned": result.pruned},
    )


@register_action("restore_drill")
def restore_drill_action(ctx: RunContext) -> JobOutcome:
    """The monthly restore drill into a scratch folder, timed against the
    RTO (REQ-OPS-BAK-17). It restores from the bucket while
    ``[backup.offsite]`` is on, else from the newest local backup, so every
    install runs one (REQ-OPS-BAK-12). Fires weekly and skips until the
    last drill is ``drill_every_days`` old."""
    from stonks.ops.offsite.service import drill_due, run_local_restore_drill, run_restore_drill

    if not drill_due(ctx.settings, now=ctx.now):
        return JobOutcome("skipped", {"reason": "not_due"})
    if ctx.settings.backup.offsite.enabled:
        result = run_restore_drill(ctx.settings, now=ctx.now)
    else:
        result = run_local_restore_drill(ctx.settings, now=ctx.now)
    detail = {
        "source": result.source,
        "backup_id": result.backup_id,
        "duration_seconds": result.duration_seconds,
        "within_rto": result.within_rto,
        "problems": result.problems[:5],
    }
    return JobOutcome("succeeded" if result.ok else "failed", detail)


def speed_check_outcome(ctx: RunContext, open_lake: Any = None) -> JobOutcome:
    """The weekly speed check on a read-only snapshot of the lake
    (REQ-OPS-PERF-13). ``open_lake`` is the app's own lake, which makes the
    snapshot fresh; without it the check reads the lab worker's newest
    snapshot and skips when there is none from the last week. It never
    opens the live lake itself."""
    from stonks.ops.speed_check import (
        DEFAULT_MAX_AGE_MINUTES,
        DEFAULT_TICKERS,
        NoSnapshotError,
        run_speed_check,
    )

    params = ctx.params
    try:
        result = run_speed_check(
            ctx.settings,
            open_lake=open_lake,
            tickers=int(params.get("tickers", DEFAULT_TICKERS)),
            max_age_minutes=float(params.get("snapshot_max_age_minutes", DEFAULT_MAX_AGE_MINUTES)),
            now=ctx.now,
        )
    except NoSnapshotError:
        return JobOutcome("skipped", {"reason": "no_snapshot"})
    detail = result.as_dict()
    detail.pop("sample")
    return JobOutcome("succeeded", detail)


@register_action("speed_check")
def speed_check_action(ctx: RunContext) -> JobOutcome:
    """Reads the newest lab snapshot only: no server here to make one."""
    return speed_check_outcome(ctx)


@register_action("price_alerts")
def price_alerts_action(ctx: RunContext) -> JobOutcome:
    """Every person's price alert rules against the latest closes, sent
    through the notification router (roadmap 20.2). ``intraday`` checks
    the latest 1m bars instead, and skips while streaming is off. The lake
    is opened read only and closed before the run writes
    (REQ-NOTIF-PRICE-16)."""
    from stonks.app.price_alerts import intraday_check_off
    from stonks.notify.router import configured_router
    from stonks.price_alerts import run_price_alerts_from
    from stonks.store.state import SqliteState

    intraday = bool(ctx.params.get("intraday"))
    if intraday and (off := intraday_check_off(ctx.settings)):
        return JobOutcome("skipped", {"reason": off})
    state = SqliteState(ctx.settings.state.path)
    try:
        out = run_price_alerts_from(
            state,
            lambda: _open_lake_for_reading(ctx),
            as_of=ctx.fire.as_of,
            publish=configured_router(state).publish,
            intraday=intraday,
        )
    finally:
        state.close()
    return JobOutcome("succeeded", out.as_dict())


@register_action("plans")
def plans_action(ctx: RunContext) -> JobOutcome:
    """Every due plan date of every person, in this process (REQ-LEAD-PLAN-2)."""
    from stonks.app.context import AppContext
    from stonks.app.plans import PlanService

    out = PlanService.standalone(AppContext(ctx.settings)).run(as_of=ctx.fire.as_of)
    return JobOutcome("succeeded", out.as_dict())


def no_futures_book(settings: Any) -> JobOutcome | None:
    """The skip of ``futures_roll`` while no portfolio has a paper book."""
    from stonks.futures.ledger import open_books, unsent_alerts
    from stonks.store.state import SqliteState

    state = SqliteState(settings.state.path)
    try:
        if open_books(state) or unsent_alerts(state):
            return None
    finally:
        state.close()
    return JobOutcome("skipped", {"reason": "no paper futures book"})


def futures_outcome(counts: dict[str, Any]) -> JobOutcome:
    """A book that could not be worked fails the job. A roll that did not
    finish does not: its owner was told and the next run tries again."""
    if counts.get("broken"):
        why = "a paper futures book could not be worked"
        return JobOutcome("failed", {**counts, "error": why})
    return JobOutcome("succeeded", counts)


@register_action("futures_roll")
def futures_roll_action(ctx: RunContext) -> JobOutcome:
    """Mark every paper futures book and roll what is due (REQ-LEAD-FUT-4)."""
    from stonks.app.context import AppContext
    from stonks.app.futures import FuturesService

    skip = no_futures_book(ctx.settings)
    if skip is not None:
        return skip
    out = FuturesService(AppContext(ctx.settings)).run(as_of=ctx.fire.as_of)
    return futures_outcome(out.as_dict())


@register_action("record_updates")
def record_updates_action(ctx: RunContext) -> JobOutcome:
    """Write each public record again after a month end (REQ-LEAD-PUB-7)."""
    from stonks.app.context import AppContext
    from stonks.app.records import RecordService

    view = RecordService(AppContext(ctx.settings)).update_published()
    return record_updates_outcome(view.model_dump(mode="json"))


@register_action("record_timestamps")
def record_timestamps_action(ctx: RunContext) -> JobOutcome:
    """Outside timestamps of the newest sealed entry of each record whose
    owner turned them on (REQ-LEAD-SEAL-4, state only)."""
    return record_timestamps_outcome(ctx.settings)


@register_action("account_cleanup")
def account_cleanup_action(ctx: RunContext) -> JobOutcome:
    """Open sign-up housekeeping: unconfirmed accounts, expired exports,
    old rate-limit rows and spent links."""
    from stonks.signup.cleanup import run_cleanup

    return cleanup_outcome(run_cleanup(ctx.settings))


@register_action("retention")
def retention_action(ctx: RunContext) -> JobOutcome:
    """The retention table (docs/retention.md) in this process, on the
    lake and state it opens."""
    from stonks.retention.job import run_retention_job
    from stonks.store.lake import DuckDBLake

    if not ctx.settings.retention.enabled:
        return JobOutcome("skipped", {"reason": "[retention] enabled = false"})
    with DuckDBLake(ctx.settings.lake.path) as lake:
        report = run_retention_job(ctx.settings, lake=lake, clock=lambda: ctx.now)
    return retention_outcome(report.as_dict())


@register_action("api_housekeeping")
def api_housekeeping_action(ctx: RunContext) -> JobOutcome:
    """Finished jobs past 30 days, old idempotency answers, and the 7-day
    notice for API tokens about to expire (state only)."""
    from stonks.app.housekeeping import run_api_housekeeping

    return JobOutcome("succeeded", run_api_housekeeping(ctx.settings))


@register_action("notification_digest")
def notification_digest_action(ctx: RunContext) -> JobOutcome:
    """Queue every person's due daily summaries (state only)."""
    from stonks.app.context import AppContext
    from stonks.app.notifications import NotificationsAppService

    return JobOutcome("succeeded", NotificationsAppService(AppContext(ctx.settings)).run_digests())


@register_action("screen_alerts")
def screen_alerts_action(ctx: RunContext) -> JobOutcome:
    """Every due screen alert of every person, run in this process on the
    lake, sent through the notification router (roadmap 23.17)."""
    from stonks.app.context import AppContext
    from stonks.app.screen_alerts import ScreenAlertService

    out = ScreenAlertService(AppContext(ctx.settings)).evaluate(as_of=ctx.fire.as_of)
    return JobOutcome("succeeded", out.as_dict())


@register_action("price_check")
def price_check_action(ctx: RunContext) -> JobOutcome:
    """The second-source price check before the tick (roadmap 23.6). Skips
    while ``[production.price_check] enabled = false``."""
    from stonks.app.price_checks import PriceCheckRunView, _view, run_configured_price_check
    from stonks.production.price_check import latest_check
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    if not ctx.settings.production.price_check.enabled:
        return JobOutcome("skipped", {"reason": "disabled"})
    state = SqliteState(ctx.settings.state.path)
    try:
        with DuckDBLake(ctx.settings.lake.path) as lake:
            report, reason = run_configured_price_check(
                ctx.settings, state, lake, ctx.fire.as_of, now=ctx.now
            )
        view = PriceCheckRunView(
            ran=report is not None,
            reason=reason,
            check=_view(latest_check(state, ctx.fire.as_of)) if report is not None else None,
        )
    finally:
        state.close()
    return price_check_outcome(ctx, view.model_dump(mode="json"))


def price_check_outcome(ctx: RunContext, view: dict[str, Any]) -> JobOutcome:
    """A ``PriceCheckRunView`` as JSON onto the run's outcome: skipped, or
    succeeded, with the operator alerted when tickers were held."""
    from stonks.notify import Notification

    if not view.get("ran"):
        return JobOutcome("skipped", {"reason": view.get("reason")})
    check = view.get("check") or {}
    status = check.get("status")
    detail = {
        "status": status,
        "compared": check.get("tickers_compared"),
        "held": check.get("held", []),
    }
    if status not in ("gaps", "systematic"):
        return JobOutcome("succeeded", detail)
    ctx.notifier.notify(
        Notification(
            level="error" if status == "systematic" else "warning",
            title=f"price check: {status}",
            message=f"{check.get('detail')}. Held: {', '.join(check.get('held', [])[:10])}",
            fields=detail,
        )
    )
    return JobOutcome("succeeded", detail, alerted=True)


@register_action("sample_check")
def sample_check_action(ctx: RunContext) -> JobOutcome:
    """The monthly sampled check of stored history (REQ-LEAD-HIST-13).
    Fires weekly, runs once the last run is ``every_days`` old, and skips
    while ``[production.sample_check] enabled = false``."""
    from stonks.app.sample_checks import run_configured_sample_check
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    if not ctx.settings.production.sample_check.enabled:
        return JobOutcome("skipped", {"reason": "disabled"})
    state = SqliteState(ctx.settings.state.path)
    try:
        with DuckDBLake(ctx.settings.lake.path, read_only=True) as lake:
            view, reason = run_configured_sample_check(ctx.settings, state, lake, now=ctx.now)
    finally:
        state.close()
    run = {"ran": view is not None, "reason": reason}
    return sample_check_outcome(
        ctx, {**run, "check": view.model_dump(mode="json") if view else None}
    )


def sample_check_outcome(ctx: RunContext, view: dict[str, Any]) -> JobOutcome:
    """A ``SampleCheckRunView`` as JSON onto the run's outcome: skipped, or
    succeeded with both match rates, the admins alerted when a half is
    under its gate."""
    from stonks.notify import Notification

    if not view.get("ran"):
        return JobOutcome("skipped", {"reason": view.get("reason")})
    check = view.get("check") or {}
    prices, statements = check.get("prices") or {}, check.get("statements") or {}
    detail = {
        "id": check.get("id"),
        "source": check.get("source"),
        "price_match_rate": prices.get("match_rate"),
        "statement_match_rate": statements.get("match_rate"),
    }
    if not check.get("alert"):
        return JobOutcome("succeeded", detail)
    low = [
        f"{half['kind']} {half['matched']} of {half['compared']} match"
        f" (needs {half['min_match_rate']:.0%})"
        for half in (prices, statements)
        if half.get("alert")
    ]
    ctx.notifier.notify(
        Notification(
            level="warning",
            title="history sample check: under the gate",
            message=f"Stored history differs from a second source: {'; '.join(low)}.",
            fields=detail,
        )
    )
    return JobOutcome("succeeded", detail, alerted=True)


@register_action("assistant_purge")
def assistant_purge_action(ctx: RunContext) -> JobOutcome:
    """Chats are purged by the API server, which may hold a running turn."""
    return JobOutcome("skipped", {"reason": "the chat purge runs in the API server"})


@register_action("briefings")
def briefings_action(ctx: RunContext) -> JobOutcome:
    """Briefings run the assistant over the API's tools, so only the api
    and in_process backends send them (roadmap 23.8)."""
    return JobOutcome("skipped", {"reason": "briefings run in the API server"})


@register_action("model_retrain")
def model_retrain_action(ctx: RunContext) -> JobOutcome:
    """Refit in this process, opening the stores like the CLI does."""
    from stonks.app.context import AppContext
    from stonks.app.model_versions import ModelVersionService, RetrainRequest
    from stonks.scheduling.jobs import SCHEDULER_ACTOR

    context = AppContext(ctx.settings)
    try:
        result = ModelVersionService(context).retrain(
            RetrainRequest.model_validate(retrain_body(ctx)), actor=SCHEDULER_ACTOR
        )
    finally:
        context.close()
    return retrain_outcome(result.model_dump(mode="json"))


@register_action("lab_verify")
def lab_verify_action(ctx: RunContext) -> JobOutcome:
    """Rerun active strategies from their manifests in this process."""
    from stonks.app.context import AppContext
    from stonks.app.lab import lab_objectives
    from stonks.app.lab_verify import LabVerifyService, VerifyRequest
    from stonks.scheduling.jobs import verify_body, verify_outcome

    context = AppContext(ctx.settings)
    try:
        result = LabVerifyService(context, objectives=lab_objectives()).verify(
            VerifyRequest.model_validate(verify_body(ctx))
        )
    finally:
        context.close()
    return verify_outcome(result.model_dump(mode="json"))


@register_action("ideas_recheck")
def ideas_recheck_action(ctx: RunContext) -> JobOutcome:
    """Check the due built-in ideas in this process (REQ-LEAD-IDEA-3)."""
    from stonks.app.context import AppContext
    from stonks.app.ideas_recheck import IdeasRecheckService, RecheckRequest
    from stonks.scheduling.jobs import recheck_body, recheck_outcome

    context = AppContext(ctx.settings)
    try:
        result = IdeasRecheckService(context).recheck(
            RecheckRequest.model_validate(recheck_body(ctx))
        )
    finally:
        context.close()
    return recheck_outcome(result.model_dump(mode="json"))


@register_action("connections_sync")
def connections_sync_action(ctx: RunContext) -> JobOutcome:
    """Sync every broker connection whose next sync is due."""
    from stonks.accounts import Scope
    from stonks.connections.service import ConnectionService
    from stonks.connections.settings import ConnectionsConfig
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        service = ConnectionService(state, ConnectionsConfig.load())
        results = service.sync_due(Scope.service("scheduler"))
    finally:
        state.close()
    failed = [r.connection_id for r in results if not r.ok]
    detail = {"connections": len(results), "failed": failed}
    return JobOutcome("failed" if failed else "succeeded", detail)


@register_action("exchange_checks")
def exchange_checks_action(ctx: RunContext) -> JobOutcome:
    """What each connected crypto exchange key may do, and whether the
    exchange is still in the EU register (REQ-LEAD-COIN-7, -9)."""
    return exchange_checks_outcome(ctx.settings, ctx.now)


@register_action("broker_health")
def broker_health_action(ctx: RunContext) -> JobOutcome:
    """Probe every configured IB Gateway (skipped when none is configured)."""
    from stonks.core.clock import FixedClock
    from stonks.production.broker_health import (
        BrokerProbe,
        IbkrLoginProbe,
        SocketProbe,
        check_gateways,
        check_order_efficiency,
        gateway_targets,
    )
    from stonks.store.state import SqliteState

    config = ctx.settings.brokers.ibkr
    targets = gateway_targets(config)
    if not targets:
        return JobOutcome("skipped", {"reason": "no_gateways"})
    probe: BrokerProbe = (
        IbkrLoginProbe(config)
        if config.health.probe == "login"
        else SocketProbe(config.health.probe_timeout_seconds)
    )
    state = SqliteState(ctx.settings.state.path)
    try:
        checks = check_gateways(
            state,
            targets,
            probe,
            config.health,
            clock=FixedClock(ctx.now),
            submit=ctx.settings.production.live.submit,
        )
        busy = check_order_efficiency(state, targets, config.efficiency, clock=FixedClock(ctx.now))
    finally:
        state.close()
    down = [c.status.gateway for c in checks if not c.status.connected]
    detail = {
        "gateways": len(checks),
        "down": down,
        "paused": sorted({s for c in checks for s in c.paused}),
        "order_efficiency": busy,
    }
    # the job alerted on its own (once a day per gateway)
    return JobOutcome("failed" if down else "succeeded", detail, alerted=bool(down))


@register_action("ibkr_reauth_reminder")
def ibkr_reauth_reminder_action(ctx: RunContext) -> JobOutcome:
    """Remind the owners to approve the weekly IBKR login."""
    from stonks.core.clock import FixedClock
    from stonks.production.broker_health import gateway_targets, send_reauth_reminder
    from stonks.store.state import SqliteState

    targets = gateway_targets(ctx.settings.brokers.ibkr)
    if not targets:
        return JobOutcome("skipped", {"reason": "no_gateways"})
    state = SqliteState(ctx.settings.state.path)
    try:
        sent = send_reauth_reminder(state, targets, clock=FixedClock(ctx.now))
    finally:
        state.close()
    return JobOutcome("succeeded", {"sent": sent})


@register_action("controls_review")
def controls_review_action(ctx: RunContext) -> JobOutcome:
    """Remind the admins of the quarter's controls review, once per quarter
    while it is not signed off (owner decision PORT8). Nothing blocks."""
    from stonks.production.controls_review import quarter_of, send_reminder
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        sent = send_reminder(state, ctx.now.date())
    finally:
        state.close()
    return JobOutcome("succeeded", {"quarter": quarter_of(ctx.now.date()), "reminded": sent})


@register_action("data_plan_reminders")
def data_plan_reminders_action(ctx: RunContext) -> JobOutcome:
    """Tell the admins 30, 7 and 1 days before a data plan's recorded end
    date (REQ-DATA-LOSS-5), once per mark. Nothing is blocked."""
    from stonks.ingest.data_plan import send_plan_reminders
    from stonks.store.state import SqliteState

    ends = ctx.settings.ensure.plan_ends
    if not any(ends.values()):
        return JobOutcome("skipped", {"reason": "no plan end date recorded"})
    state = SqliteState(ctx.settings.state.path)
    try:
        sent = send_plan_reminders(state, ends, ctx.now.date())
    finally:
        state.close()
    return JobOutcome("succeeded", {"reminded": sent})


@register_action("lab_stalls")
def lab_stalls_action(ctx: RunContext) -> JobOutcome:
    """Alert the owner and the admins of every lab job whose progress has
    not moved for ``[production.health] stalled_lab_job_minutes`` (owner
    LAB1, REQ-LAB-RUN-13), once per job. Nothing is stopped."""
    from stonks.app.lab_stalls import send_stall_alerts

    minutes = ctx.settings.production.health.stalled_lab_job_minutes
    stalled = send_stall_alerts(ctx.settings.state.path, minutes=minutes, now=ctx.now)
    return JobOutcome("succeeded", {"stalled": stalled, "minutes": minutes})


@register_action("platform_alerts")
def platform_alerts_action(ctx: RunContext) -> JobOutcome:
    """Send the platform monitor's warnings and a stale-backup warning to
    the admins, once per episode (docs/monitoring.md "Alerts"). Skips with
    no monitor token, a silent monitor or a deploy under way."""
    from stonks.platform_alerts.job import run_job

    status, detail = run_job(ctx.settings, ctx.now)
    return JobOutcome(status, detail)


@register_action("strategy_reviews")
def strategy_reviews_action(ctx: RunContext) -> JobOutcome:
    """Tell the admins of every approved strategy whose periodic review is
    due (owner STRAT5, REQ-STRAT-MON-4), once per due date. Nothing pauses.
    It also records the hash of bundles stored before hashes were kept
    (REQ-STRAT-REG-18). A failure there never fails the reviews."""
    from stonks.logging import get_logger
    from stonks.registry.reviews import send_review_alerts
    from stonks.registry.store import StrategyRegistry
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        due = send_review_alerts(state, ctx.now.date(), ctx.settings.registry.review_days())
        detail: dict[str, Any] = {"due": due}
        try:
            registry = StrategyRegistry(state, ctx.settings.registry.artifacts_dir)
            if hashed := registry.record_missing_hashes():
                detail["hashed"] = hashed
        except Exception as exc:
            get_logger("stonks.scheduling").warning("artifact_hashes.failed", error=str(exc))
    finally:
        state.close()
    return JobOutcome("succeeded", detail)


@register_action("slo_report")
def slo_report_action(ctx: RunContext) -> JobOutcome:
    """Warn the admins of a spent error budget, once a quarter per service
    level, and send the 28-day results once a week (docs/slo.md)."""
    from stonks.slo.job import run_job

    status, detail = run_job(ctx.settings, ctx.now)
    return JobOutcome(status, detail)


@register_action("pnl_agreement")
def pnl_agreement_action(ctx: RunContext) -> JobOutcome:
    """Compare each book's realised P&L of the year so far in the journal
    and in tax (before wash sales) and tell the admins about any difference
    (REQ-BOOKS-PNL-16). Nothing changes."""
    from stonks.app.context import AppContext
    from stonks.app.pnl_agreement import PnlAgreementService, report_differences
    from stonks.notify.router import configured_router
    from stonks.store.state import SqliteState

    today = ctx.now.date()
    results = PnlAgreementService(AppContext(ctx.settings)).check_all(today)
    state = SqliteState(ctx.settings.state.path)
    try:
        alerted = report_differences(results, today, configured_router(state).publish)
    finally:
        state.close()
    return JobOutcome(
        "succeeded",
        {
            "checked": len(results),
            "differing": [r.detail() for r in results if not r.result.agrees],
            "alerted": alerted,
        },
    )


@register_action("live_submit")
def live_submit_action(ctx: RunContext) -> JobOutcome:
    """Send the approved order tickets due now (roadmap 19.8). It reads the
    real time, not the fire time, so a late run never sends late: tickets
    past their deadline expire instead. Skips while no ticket is open."""
    from stonks.production.live.gap import lake_quote_reader
    from stonks.production.not_trading import not_trading_reader
    from stonks.production.settings_builder import submit_broker_opener
    from stonks.production.submit import submit_tickets
    from stonks.production.ticket_splits import lake_split_reader, rescale_waiting_tickets
    from stonks.production.tickets import open_ticket_count, tickets_recorded
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        if not tickets_recorded(state) or not open_ticket_count(state):
            return JobOutcome("skipped", {"reason": "no_open_tickets"})
        # a split since the decision: the ticket goes out in new shares
        rescale_waiting_tickets(
            state,
            lake_split_reader(lambda: _open_lake_for_reading(ctx)),
            ctx.now.astimezone(UTC).date(),
        )
        result = submit_tickets(
            state,
            submit_broker_opener(ctx.settings, state),
            risk=ctx.settings.production.risk,
            live=ctx.settings.production.live,
            actions_for=_lake_actions(ctx),
            # read only for a broker with no pre-open quotes (eToro, Alpaca)
            lake_quotes=lake_quote_reader(lambda: _open_lake_for_reading(ctx)),
            not_trading=not_trading_reader(
                lambda: _open_lake_for_reading(ctx), ctx.settings.production.universe
            ),
        )
    finally:
        state.close()
    detail = submit_detail(result)
    return JobOutcome("failed" if result.failed or detail["errors"] else "succeeded", detail)


@register_action("options_live")
def options_live_action(ctx: RunContext) -> JobOutcome:
    """Live options (roadmap 17.8). ``params.phase``: ``plan`` (after the
    close: book assignments, plan expiry closes and rolls as held tickets)
    or ``watch`` (expiry day: alert on a short option still held in or near
    the money). Skips while no portfolio trades options. While an admin has
    live options off nothing opens, and closes and alerts go on."""
    from stonks.options.live.run import run_options_live
    from stonks.production.settings_builder import submit_broker_opener
    from stonks.store.state import SqliteState

    settings = ctx.settings.production.options
    phase = "watch" if ctx.params.get("phase") == "watch" else "plan"
    state = SqliteState(ctx.settings.state.path)
    try:
        result = run_options_live(
            state,
            submit_broker_opener(ctx.settings, state),
            settings=settings,
            live=ctx.settings.production.live,
            risk=ctx.settings.production.risk,
            as_of=ctx.fire.as_of,
            phase=phase,
        )
    finally:
        state.close()
    detail = result.detail()
    if not result.portfolios:
        return JobOutcome("skipped", {"reason": "no_option_portfolios", **detail})
    return JobOutcome("failed" if result.errors else "succeeded", detail)


def options_strategies_outcome(service: Any, as_of: Any) -> JobOutcome:
    """One day of every running options strategy (REQ-LEAD-OPT-1), shared
    by the local and the in-process backend."""
    view = service.evaluate(as_of)
    detail = {"runs": view.runs, "failed": view.failed, "strategies": view.detail}
    if view.skipped:
        return JobOutcome("skipped", {"reason": "no_option_strategies"})
    return JobOutcome("failed" if view.failed else "succeeded", detail)


@register_action("options_strategies")
def options_strategies_action(ctx: RunContext) -> JobOutcome:
    """The options strategies that run each day (REQ-LEAD-OPT-1): the
    paper broker's day and the next orders. Skips while none runs."""
    from stonks.app.context import AppContext
    from stonks.app.option_strategies import OptionStrategyService

    return options_strategies_outcome(
        OptionStrategyService(AppContext(ctx.settings)), ctx.fire.as_of
    )


@register_action("live_stops")
def live_stops_action(ctx: RunContext) -> JobOutcome:
    """Place, resize and cancel the protective stops of every live book
    after the opening auction (roadmap 19.10), so an entry that filled this
    morning is protected before the evening tick. Skips while no live book
    turns stops on and none has a working stop. The lake is opened read
    only for the ATR and for stock splits. While another process holds it,
    stops are priced with ``fallback_pct`` instead, and a position the ledger
    does not explain keeps the stop it has."""
    from stonks.production.live.stops import live_books_of, stops_recorded, sync_live_books
    from stonks.production.settings_builder import (
        build_tick_settings,
        connection_traders,
        submit_broker_opener,
    )
    from stonks.production.tick import load_tick_plan
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        if not stops_recorded(state):
            return JobOutcome("skipped", {"reason": "no_live_stops"})
        tick_settings = build_tick_settings(ctx.settings, [])
        traders = connection_traders(state, ctx.settings.lake.path)
        plan = load_tick_plan(state, tick_settings, traders=traders, dry_run=True)
        books = live_books_of(plan, tick_settings)
        working = state.sql(
            "SELECT COUNT(*) AS n FROM orders WHERE protective = 1"
            " AND status IN ('pending', 'partially_filled')"
        )[0]["n"]
        if not any(b.enabled for b in books) and not working:
            return JobOutcome("skipped", {"reason": "no_live_stops"})
        with contextlib.ExitStack() as stack:
            lake = _read_lake(ctx, stack)
            result = sync_live_books(
                state, lake, books, submit_broker_opener(ctx.settings, state), as_of=ctx.fire.as_of
            )
    finally:
        state.close()
    errors = {pid: r["error"] for pid, r in result.items() if "error" in r}
    detail = {"books": result, "errors": errors}
    return JobOutcome("failed" if errors else "succeeded", detail)


@register_action("stop_watch")
def stop_watch_action(ctx: RunContext) -> JobOutcome:
    """Alert the owner of a filled real-money entry that still has no stop
    the broker confirmed (REQ-EXEC-DOWN-4). Reads the state store, and the
    lake for stock splits: while another process holds it, the splits the
    daily run recorded. Skips while no portfolio trades real money."""
    from stonks.production.live.real_money import real_money_portfolios
    from stonks.production.live.stop_support import portfolio_stop_support
    from stonks.production.live.unprotected import alert_missing_stops
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        books = real_money_portfolios(state, ctx.settings)
        if not books:
            return JobOutcome("skipped", {"reason": "no_real_money"})
        result = alert_missing_stops(
            state,
            ctx.settings.production.risk,
            books,
            now=ctx.now,
            actions_for=_lake_actions(ctx),
            settings=ctx.settings.production.live.stop_alert,
            support_for=lambda pid: portfolio_stop_support(state, ctx.settings, pid),
        )
    finally:
        state.close()
    detail = {
        "portfolios": result.portfolios,
        "late": len(result.late),
        "unread": list(result.failed),
    }
    return JobOutcome("failed" if result.failed else "succeeded", detail)


def _open_lake_for_reading(ctx: RunContext) -> Any:
    """A context manager over the lake: the server's own connection when
    the executor runs inside ``stonks serve`` (a second, read-only open is
    refused in the process that holds it), else a read-only open."""
    server_lake = getattr(ctx.executor, "open_lake", None)
    if server_lake is not None:
        return server_lake()
    from stonks.store.lake import DuckDBLake

    return DuckDBLake(ctx.settings.lake.path, read_only=True)


def _read_lake(ctx: RunContext, stack: contextlib.ExitStack) -> Any:
    """The lake for reading, kept open on ``stack``, or ``None`` when
    another process holds it."""
    try:
        return stack.enter_context(_open_lake_for_reading(ctx))
    except Exception:
        return None


@register_action("algo_slices")
def algo_slices_action(ctx: RunContext) -> JobOutcome:
    """Send the child slices that are due, skip those past their window,
    and settle each parent from its children (roadmap 23.16). Skips while
    no parent order is working."""
    from stonks.production.algo_slices import open_parent_count, work_parents
    from stonks.production.settings_builder import submit_broker_opener
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        if not open_parent_count(state):
            return JobOutcome("skipped", {"reason": "no_working_parents"})
        result = work_parents(state, submit_broker_opener(ctx.settings, state))
    finally:
        state.close()
    detail = result.detail()
    return JobOutcome("failed" if result.failed or result.errors else "succeeded", detail)


@register_action("halt_cancels")
def halt_cancels_action(ctx: RunContext) -> JobOutcome:
    """Send the cancels the kill switch could not send while the gateway
    was down (REQ-EXEC-HALT-10). Opening the broker is the reconnect. Skips
    while none is pending. Reads the state store and the broker only."""
    from stonks.production.halt_cancels import pending_cancels, retry_pending_cancels
    from stonks.production.settings_builder import submit_broker_opener
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        if not pending_cancels(state):
            return JobOutcome("skipped", {"reason": "no_pending_cancels"})
        result = retry_pending_cancels(state, submit_broker_opener(ctx.settings, state))
    finally:
        state.close()
    return JobOutcome("failed" if result.pending else "succeeded", result.detail())


def submit_detail(result: Any) -> dict[str, Any]:
    """A job run's detail for a :class:`~stonks.production.submit.SubmitResult`."""
    return {
        "sent": result.sent,
        "failed": result.failed,
        "held": sum(p.held for p in result.portfolios),
        "expired": len(result.expired),
        "settled": result.settled,
        "errors": {
            p.portfolio_id: p.reason for p in result.portfolios if p.status in ("error", "skipped")
        },
    }


@register_action("live_margin")
def live_margin_action(ctx: RunContext) -> JobOutcome:
    """Read every margin account on an IB Gateway and alert when its cushion
    is thin (roadmap 19.13). Skips while no gateway lists a portfolio with
    a margin profile, which is the default."""
    from stonks.core.clock import FixedClock
    from stonks.production.live.margin import margin_portfolios, run_margin_monitor
    from stonks.store.state import SqliteState

    config = ctx.settings.brokers.ibkr
    listed = [pid for gw in config.gateways.values() for pid in gw.portfolios]
    if not listed:
        return JobOutcome("skipped", {"reason": "no_gateways"})
    state = SqliteState(ctx.settings.state.path)
    try:
        if not margin_portfolios(state, listed):
            return JobOutcome("skipped", {"reason": "no_margin_accounts"})
        results = run_margin_monitor(
            state,
            config,
            ctx.settings.production.risk.rules.margin_call,
            clock=FixedClock(ctx.now),
        )
    finally:
        state.close()
    levels = {r.portfolio_id: r.check.level for r in results if r.check is not None}
    unread = sorted(r.portfolio_id for r in results if r.check is None)
    thin = sorted(pid for pid, level in levels.items() if level in ("reduce", "call"))
    detail = {"levels": levels, "unread": unread}
    # each thin account alerted its owner on its own
    return JobOutcome("failed" if thin or unread else "succeeded", detail, alerted=bool(thin))


@register_action("live_reconcile")
def live_reconcile_action(ctx: RunContext) -> JobOutcome:
    """Reconcile every live portfolio against its IB Gateway (skipped when
    no gateway lists a portfolio). ``params.only_live_coins``: only the
    real-money portfolios that hold coins, skipped while none does
    (``crypto_reconcile``, every day, REQ-LEAD-COIN-4)."""
    from stonks.core.clock import FixedClock
    from stonks.production.live.checks import check_kind, run_gateway_checks
    from stonks.production.live.coins import live_coin_holdings
    from stonks.store.state import SqliteState

    config = ctx.settings.brokers.ibkr
    if not any(gw.portfolios for gw in config.gateways.values()):
        return JobOutcome("skipped", {"reason": "no_gateways"})
    kind = check_kind(str(ctx.params.get("kind", "adhoc")))
    state = SqliteState(ctx.settings.state.path)
    try:
        only: list[str] | None = None
        if ctx.params.get("only_live_coins"):
            only = sorted(live_coin_holdings(state, ctx.settings, now=ctx.now))
            if not only:
                return JobOutcome("skipped", {"reason": "no_live_coins"})
        results = run_gateway_checks(
            state,
            config,
            kind,
            settings=ctx.settings.production.live,
            clock=FixedClock(ctx.now),
            actions_for=_lake_actions(ctx),
            settlement=ctx.settings.production.risk.rules.account_rules,
            portfolio_ids=only,
        )
        _stamp_fee_rates(ctx, state)
    finally:
        state.close()
    statuses = {r.report.portfolio_id: r.status for r in results}
    bad = sorted(pid for pid, st in statuses.items() if st in ("drift", "outage", "fault"))
    detail = {"kind": kind, "statuses": statuses, "reports": [r.report.id for r in results]}
    # each check alerted its owner on its own
    return JobOutcome("failed" if bad else "succeeded", detail, alerted=bool(bad))


def _stamp_fee_rates(ctx: RunContext, state: Any) -> None:
    """The FX rate of every commission in another currency (REQ-EXEC-ORD-7).
    The lake is opened only when a fill needs a rate. While another process
    holds it the fills wait for the next check or the daily run."""
    from stonks.execution.fee_fx import stamp_fee_rates
    from stonks.fx import load_fx_rates

    def rates(currencies: Any) -> Any:
        with _open_lake_for_reading(ctx) as lake:
            return load_fx_rates(lake, currencies)

    stamp_fee_rates(state, rates)


def _lake_actions(ctx: RunContext) -> Any:
    """Splits for the reconciliation checks, from the lake when it can be
    read (another process may hold it)."""
    from stonks.production.corporate_actions import actions_reader

    return actions_reader(lambda: _open_lake_for_reading(ctx))


def _open_lake_members(lake: Any) -> MembersResolver:
    """Members from a lake this action already holds open."""

    def members(universe_id: str, day: Any) -> list[str]:
        from stonks.production.universe import production_tickers

        return production_tickers(lake, universe_id, day)

    return members


@register_action("universes_refresh")
def universes_refresh_action(ctx: RunContext) -> JobOutcome:
    """Refresh every stored universe, then fetch its members' missing bars
    over the trailing ``ensure_days`` (``[ensure]`` settings)."""
    from stonks.app.context import AppContext
    from stonks.app.lab import build_data_ensurer
    from stonks.app.universe_access import UniverseAccess
    from stonks.core.interval import Interval
    from stonks.ingest.sources.registry import DEFAULT_SOURCE_ID
    from stonks.store.lake import DuckDBLake
    from stonks.universes import UniverseStore, refresh_universe
    from stonks.universes.refresh import plain_refresh_error

    settings = ctx.settings
    access = UniverseAccess(AppContext(settings))
    start, end = ensure_window(ctx)
    interval = Interval.parse(str(ctx.params.get("interval", "1d")))
    source_id = str(ctx.params.get("source") or DEFAULT_SOURCE_ID)
    results: dict[str, dict[str, Any]] = {}
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate()
        for definition in UniverseStore(lake).list():
            uid = definition.id
            try:
                refreshed = refresh_universe(
                    lake,
                    uid,
                    as_of=ctx.fire.as_of,
                    source_factory=lambda sid: build_source(
                        sid or DEFAULT_SOURCE_ID, settings.sources
                    ),
                    allowed=access.check_base,
                )
            except Exception as exc:  # one broken universe must not stop the rest
                results[uid] = {"refresh": "failed", "refresh_error": plain_refresh_error(exc)}
                continue
            step: dict[str, Any] = {"refresh": "succeeded", "members": refreshed.members}
            if ctx.params.get("ensure", True):
                try:
                    report = build_data_ensurer(
                        settings, lake, build_source(source_id, settings.sources)
                    ).ensure(lake.members_between(uid, start, end), start, end, interval)
                    step |= {
                        "ensure": "succeeded",
                        "tickers_fetched": report.tickers_fetched,
                        "tickers_failed": report.tickers_failed,
                        "warnings": report.warnings,
                    }
                except Exception as exc:
                    step |= {"ensure": "failed", "ensure_error": f"{exc}"}
            results[uid] = step
    return universes_outcome(results)


@register_action("calendars_refresh")
def calendars_refresh_action(ctx: RunContext) -> JobOutcome:
    """The event calendars and the upcoming-event notifications, in this
    process (roadmap 20.7)."""
    from stonks.app.calendars import CalendarRefreshRequest
    from stonks.calendars.alerts import check_event_alerts
    from stonks.ingest.wiring import build_ingest_pipeline
    from stonks.notify.router import configured_router
    from stonks.scheduling.api_backend import calendar_job_outcome, calendar_refresh_body
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    request = CalendarRefreshRequest.model_validate(calendar_refresh_body(ctx))
    assert request.start is not None and request.end is not None
    source = build_source(request.source, ctx.settings.sources)
    with DuckDBLake(ctx.settings.lake.path) as lake:
        lake.migrate()
        result = build_ingest_pipeline(ctx.settings, source, lake).run_calendars(
            request.start,
            request.end,
            tickers=request.tickers,
            countries=request.countries,
            kinds=request.kinds,
        )
        view: dict[str, Any] = {
            "run_id": result.run_id,
            "status": result.status,
            "calendars_ok": result.tickers_ok,
            "calendars_failed": result.tickers_failed,
        }
        if request.alerts:
            with SqliteState(ctx.settings.state.path) as state:
                report = check_event_alerts(
                    lake, configured_router(state), ctx.fire.as_of, days_ahead=request.alert_days
                )
            view["alerts"] = {"sent": report.sent}
    return calendar_job_outcome("succeeded", None, view, f"ingest_run_{result.run_id}")


@register_action("backfill_topup")
def backfill_topup_action(ctx: RunContext) -> JobOutcome:
    """The backfill's daily top-up in this process, which opens the lake
    itself: only while no ``stonks serve`` holds it."""
    from stonks.app import backfill_topup as topup
    from stonks.scheduling.jobs import backfill_topup_body, backfill_topup_outcome
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    request = topup.BackfillTopupRequest.model_validate(backfill_topup_body(ctx))
    topup.check_request(ctx.settings, request)
    source = topup.default_source(ctx.settings)
    clock, sleep = topup.default_runtime()
    try:
        with (
            DuckDBLake(ctx.settings.lake.path) as lake,
            SqliteState(ctx.settings.state.path) as state,
        ):
            view = topup.run_topup(
                ctx.settings, lake, state, request, source=source, clock=clock, sleep=sleep
            )
    finally:
        close = getattr(source, "close", None)
        if close is not None:
            close()
    return backfill_topup_outcome("succeeded", None, view.model_dump(mode="json"))


@register_action("backfill_refresh")
def backfill_refresh_action(ctx: RunContext) -> JobOutcome:
    """The backfill it starts lives inside the app. Without one, ``stonks
    ingest backfill run`` fetches the parts that are due."""
    return JobOutcome("skipped", {"reason": "backfill_not_in_app"})


@register_action("live_gate_days")
def live_gate_days_action(ctx: RunContext) -> JobOutcome:
    """Record the session's gate metrics for every portfolio in
    ``broker_paper`` or higher (roadmap 19.9) and alert the owner of a week
    that was not clean. It never changes a stage or an allocation. Skips
    while no portfolio is past ``sim_paper``."""
    from stonks.store.lake import DuckDBLake

    return live_gate_days_outcome(ctx, lambda: DuckDBLake(ctx.settings.lake.path, read_only=True))


def live_gate_days_outcome(
    ctx: RunContext,
    open_lake: Callable[[], AbstractContextManager[Any]],
    record: Callable[[date], int] | None = None,
) -> JobOutcome:
    """The ``live_gate_days`` job. ``open_lake`` is the caller's own way to
    read the lake: one process holds it, and inside the server only the
    server's own connection opens. ``record`` stores the real-money records
    of the session (default: here, through ``open_lake``)."""
    from stonks.app.reruns import record_real_money
    from stonks.core.clock import FixedClock
    from stonks.insights.flows import lake_fx_loader
    from stonks.production.live.gates import live_portfolios, owner_alert, record_gate_days
    from stonks.production.order_kinds import order_routes
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        if not live_portfolios(state):
            return JobOutcome("skipped", {"reason": "no_live_portfolios"})
        run = record_gate_days(
            state,
            ctx.fire.as_of,
            settings=ctx.settings.production.live.stages,
            alert=owner_alert(state),
            clock=FixedClock(ctx.now),
            # a deposit in another currency is converted for the book return
            fx_loader=lake_fx_loader(open_lake),
            routes=order_routes(
                state, ctx.settings.brokers.kind, ibkr=ctx.settings.brokers.ibkr.orders
            ),
        )
        # REQ-LEAD-GAP-1, -10: the three returns of each real-money
        # portfolio, and why they differ
        records = (
            record(run.day)
            if record is not None
            else record_real_money(ctx.settings, state, run.day, now=ctx.now, open_lake=open_lake)
        )
    finally:
        state.close()
    return JobOutcome(
        "succeeded",
        {
            "session": run.day.isoformat(),
            "recorded": len(run.recorded),
            "clean": sum(1 for g in run.recorded if g.clean),
            "dirty_weeks": list(run.dirty_weeks),
            "real_money_records": records,
        },
    )


def trial_reruns_outcome(view: Mapping[str, Any]) -> JobOutcome:
    """A ``TrialRerunsView`` as JSON onto the run's outcome."""
    if view.get("reason"):
        return JobOutcome("skipped", {"reason": view["reason"]})
    return JobOutcome("succeeded", {k: view.get(k) for k in ("ran", "failed", "moved")})


@register_action("trial_reruns")
def trial_reruns_action(ctx: RunContext) -> JobOutcome:
    """The weekly rerun of each strategy on trial over its days on trial
    (REQ-LEAD-GAP-9). It counts no look."""
    from stonks.app.reruns import rerun_on_trial
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    state = SqliteState(ctx.settings.state.path)
    try:
        view = rerun_on_trial(
            ctx.settings,
            state,
            ctx.fire.as_of,
            now=ctx.now,
            open_lake=lambda: DuckDBLake(ctx.settings.lake.path, read_only=True),
        )
    finally:
        state.close()
    return trial_reruns_outcome(view.model_dump(mode="json"))


@register_action("engine_start")
def engine_start_action(ctx: RunContext) -> JobOutcome:
    """The engine is its own process, controlled through files next to the
    state DB, so every backend starts it the same way (roadmap 21.2.5)."""
    from stonks.scheduling.jobs import engine_start_job

    return engine_start_job(ctx)


@register_action("engine_stop")
def engine_stop_action(ctx: RunContext) -> JobOutcome:
    """Every backend stops the engine the same way (roadmap 21.2.5)."""
    from stonks.scheduling.jobs import engine_stop_job

    return engine_stop_job(ctx)
