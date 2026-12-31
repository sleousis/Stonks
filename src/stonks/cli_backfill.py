"""``stonks ingest backfill``: the resumable EODHD backfill (docs/backfill.md).
Mounted under ``stonks ingest`` by :mod:`stonks.cli`.

``run`` writes the lake, so it needs the lake free (stop ``stonks serve``).
``status``, ``failed`` and ``retry`` only touch the state database.
``start``, ``pause``, ``resume`` and ``retry`` need a ``--reason``, kept in
the audit log.

``start``, ``pause`` and ``resume`` ask the running app to do it (the app
is then the lake's one writer, ``[ingest.backfill] run_in_app``). They use
``--server``, else ``STONKS_API_URL``, ``[scheduler].api_url`` or
``[mcp].api_url``, with an admin's personal token in ``STONKS_CLI_TOKEN``
(``STONKS_API_TOKEN`` until the next release). ``status`` reads the app
only when one of the first three names it, else the state database."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

import typer
from rich.markup import escape
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks.cli_common import (
    JSON_FLAG,
    ExitCode,
    app_client,
    ask_app,
    console,
    err_console,
    print_json,
    shell_actor_name,
    split_csv,
)
from stonks.cli_forward import through_app

app = typer.Typer(help="Resumable full backfill from EODHD", no_args_is_help=True)

_PHASES = typer.Option(
    None, "--phases", help="comma-separated phase ids (default: all, see `status`)"
)


def _settings() -> Any:
    from stonks.cli import _settings as load

    return load()


_REASON = typer.Option(..., "--reason", help="why (kept in the audit log)")

_SERVER = typer.Option(
    None,
    "--server",
    help="the running app's URL (default STONKS_API_URL, \\[scheduler].api_url "
    "or \\[mcp].api_url); uses STONKS_CLI_TOKEN",
)


def _client(url: str, token: str | None) -> Any:
    from stonks.scheduling.api_client import SchedulerApiClient

    return SchedulerApiClient(url, token=token)


def _configured_server(settings: Any) -> str | None:
    """The app URL the settings or environment name, if any."""
    import os

    from stonks.scheduling.config import resolved_api_url

    return resolved_api_url(settings.scheduler, os.environ)


def _ask_app(server: str | None, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the running app; a refusal or an unreachable app exits with 2."""
    client = app_client(server, _client)
    try:
        return ask_app(client, method, path, body)
    finally:
        client.close()


def _print_job(view: dict[str, Any]) -> None:
    line = f"backfill in the app: [bold]{view.get('state')}[/bold]"
    if view.get("detail"):
        line += f" ({view['detail']})"
    if view.get("error"):
        line += f", error: {view['error']}"
    console.print(line)


def _state(settings: Any) -> Any:
    from stonks.ingest.backfill.state import BackfillState
    from stonks.store.state import SqliteState

    sqlite = SqliteState(settings.state.path)
    state = BackfillState(sqlite)
    if not state.ready():
        sqlite.close()
        err_console.print(
            "[red]the state database has no backfill tables:[/red] run `stonks db init`"
        )
        raise typer.Exit(code=2)
    return sqlite, state


@app.command("run")
@through_app(app_writes.backfill_run, audit="backfill.run")
def run(
    phases: str | None = _PHASES,
    exchanges: str | None = typer.Option(
        None,
        "--exchanges",
        help="only units of these exchange codes, e.g. US,LSE (market-wide phases still run)",
    ),
    max_calls: int | None = typer.Option(
        None, "--max-calls", min=1, help="stop after this many API calls in this run"
    ),
    budget: int | None = typer.Option(
        None, "--budget", min=1, help="API calls a UTC day may reach (default \\[ingest.backfill])"
    ),
    until_budget: bool = typer.Option(
        False,
        "--until-budget",
        help="exit when today's budget is spent instead of sleeping until the reset",
    ),
) -> None:
    """Fetch everything the plan offers, phase by phase, resuming where the
    last run stopped. Sleeps through each UTC midnight reset unless
    --until-budget is given (then a scheduler reruns it)."""
    from stonks.config import load_settings
    from stonks.ingest.backfill.pulse import PulseWriter
    from stonks.ingest.backfill.service import (
        BackfillSetupError,
        build_runner,
        check_plan,
        free_source_factory,
        limit_duckdb,
        low_disk_watch,
        make_pipeline_factory,
    )
    from stonks.ingest.sources.registry import SourceConfigError, build_eodhd
    from stonks.store.lake import DuckDBLake

    settings = _settings()
    cfg = settings.ingest.backfill
    try:
        check_plan("eodhd", settings.ensure.plans)
        source = build_eodhd(
            settings.sources, metadata_workers=cfg.network_threads, news_limit=cfg.news_limit
        )
    except (BackfillSetupError, SourceConfigError) as exc:
        err_console.print(f"[red]cannot start:[/red] {exc}")
        raise typer.Exit(code=2) from exc
    sqlite, state = _state(settings)
    pulse = PulseWriter(settings.state.path, clock=lambda: datetime.now(UTC))
    try:
        with DuckDBLake(settings.lake.path) as lake:
            # instruments (007), the reference tables (026) and the insider
            # trade lines (043) the phases write
            wanted = {"instruments", "treasury_rates", "insider_transactions_replaced"}
            if not wanted <= set(lake.tables()):
                err_console.print("[red]the lake is not migrated:[/red] run `stonks db init`")
                raise typer.Exit(code=2)
            limit_duckdb(lake, cfg)
            runner, _budget = build_runner(
                source=source,
                lake=lake,
                state=state,
                settings=cfg,
                make_pipeline=make_pipeline_factory(
                    lake,
                    settings.ingest.quality,
                    settings.ensure.adjustment_tolerance,
                    state_path=settings.state.path,
                ),
                phases=split_csv(phases) or None,
                exchanges=split_csv(exchanges) or None,
                max_calls=max_calls,
                until_budget=until_budget,
                daily_budget=budget,
                sources=free_source_factory(settings.sources),
                low_disk=low_disk_watch(load_settings()),
                pulse=pulse,
            )
            pulse.start()
            try:
                report = runner.run()
            finally:
                pulse.end()
    except ValueError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    finally:
        sqlite.close()
        close = getattr(source, "close", None)
        if close is not None:
            close()
    console.print(
        f"stopped: [bold]{report.stopped}[/bold] ({report.detail}); "
        f"{report.units_done} done, {report.units_retry} to retry, "
        f"{report.units_failed} failed, {report.calls} API calls"
    )
    if report.stopped == "disk":
        raise typer.Exit(code=ExitCode.FAILED)


@app.command("start")
def start(
    phases: str | None = _PHASES,
    exchanges: str | None = typer.Option(
        None, "--exchanges", help="only units of these exchange codes, e.g. US,LSE"
    ),
    budget: int | None = typer.Option(
        None, "--budget", min=1, help="API calls a UTC day may reach (default \\[ingest.backfill])"
    ),
    reason: str = _REASON,
    server: str | None = _SERVER,
) -> None:
    """Start the backfill inside the running app (needs \\[ingest.backfill]
    run_in_app = true). It resumes where the last run stopped."""
    body: dict[str, Any] = {"reason": reason}
    if split_csv(phases):
        body["phases"] = split_csv(phases)
    if split_csv(exchanges):
        body["exchanges"] = split_csv(exchanges)
    if budget is not None:
        body["budget"] = budget
    _print_job(_ask_app(server, "POST", "/api/ingest/backfill/start", body))


@app.command("pause")
def pause(reason: str = _REASON, server: str | None = _SERVER) -> None:
    """Pause the app's backfill once its batch in flight is stored."""
    _print_job(_ask_app(server, "POST", "/api/ingest/backfill/pause", {"reason": reason}))


@app.command("resume")
def resume(reason: str = _REASON, server: str | None = _SERVER) -> None:
    """Resume the app's paused backfill."""
    _print_job(_ask_app(server, "POST", "/api/ingest/backfill/resume", {"reason": reason}))


@app.command("status")
def status(
    phases: str | None = _PHASES,
    as_json: bool = JSON_FLAG,
    server: str | None = typer.Option(
        None,
        "--server",
        help="read the running app at this URL (default STONKS_API_URL or "
        "\\[scheduler].api_url when set, else the state database)",
    ),
) -> None:
    """Per phase: done, failed, waiting to retry and left, calls spent,
    calls still needed; today's calls and the days left at the budget.
    Read from the running app, it also says whether it runs or is paused."""
    from stonks.ingest.backfill.service import backfill_status

    settings = _settings()
    url = server or _configured_server(settings)
    if url:
        view = _ask_app(url, "GET", "/api/ingest/backfill/status")
        wanted = set(split_csv(phases))
        if wanted:
            view["phases"] = [p for p in view["phases"] if p["phase"] in wanted]
        if as_json:
            print_json(view)
            return
        _print_job(view)
        _print_status(view)
        return
    sqlite, state = _state(settings)
    try:
        report = backfill_status(state, settings.ingest.backfill, phases=split_csv(phases) or None)
    except ValueError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    finally:
        sqlite.close()
    today = report.today
    payload = {
        "phases": [
            {
                "phase": p.phase,
                "title": p.title,
                "listed": p.listed,
                "done": p.done,
                "failed": p.failed,
                "retry": p.retry,
                "remaining": p.remaining,
                "calls": p.calls,
                "rows": p.rows,
                "calls_left": p.calls_left,
                "fetched_at": p.fetched_at.isoformat() if p.fetched_at else None,
                "refresh_left": p.refresh_left,
                "refresh_days": p.refresh_days,
            }
            for p in report.phases
        ],
        "today": {
            "day": today.day.isoformat(),
            "calls": today.calls,
            "vendor_used": today.vendor_used,
            "vendor_limit": today.vendor_limit,
        },
        "daily_budget": report.daily_budget,
        "calls_left": report.calls_left,
        "eta_days": round(report.eta_days, 1),
    }
    if as_json:
        print_json(payload)
        return
    _print_status(payload)


def _print_status(view: dict[str, Any]) -> None:
    table = Table(title="backfill")
    for column in ("phase", "done", "failed", "retry", "left", "calls", "calls left", "last"):
        # phase ids and "not listed yet" stay on one line on a narrow terminal
        table.add_column(
            column,
            justify="left" if column == "phase" else "right",
            no_wrap=column in ("phase", "left"),
        )
    for p in view["phases"]:
        if not p["listed"]:
            table.add_row(p["phase"], "", "", "", "not listed yet", "", "", "")
            continue
        table.add_row(
            p["phase"],
            f"{p['done']:,}",
            f"{p['failed']:,}",
            f"{p['retry']:,}",
            f"{p['remaining']:,}",
            f"{p['calls']:,}",
            f"{p['calls_left'] or 0:,}",
            (p.get("fetched_at") or "")[:10],
        )
    console.print(table)
    today = view["today"]
    vendor = (
        f", the vendor counted {today['vendor_used']:,} of {today['vendor_limit'] or 0:,}"
        if today["vendor_used"] is not None
        else ""
    )
    console.print(f"today ({today['day']} UTC): {today['calls']:,} calls by the backfill{vendor}")
    eta = view["eta_days"]
    days = f"{eta:.1f} days" if eta is not None else "no estimate"
    console.print(
        f"about {view['calls_left']:,} calls left for listed phases, "
        f"{days} at {view['daily_budget']:,} a day"
    )


@app.command("preview")
@through_app(app_writes.backfill_preview)
def preview(
    phase: str = typer.Argument("insider_lines", help="a phase that runs on request only"),
    as_json: bool = JSON_FLAG,
) -> None:
    """What a phase that runs on request only would do: how much it reads
    again and about how long it takes. Nothing runs. Start it with
    `stonks ingest backfill run --phases PHASE`, or `start` in the app."""
    from stonks.ingest.backfill.service import phase_preview
    from stonks.store.lake import DuckDBLake

    with DuckDBLake(_settings().lake.path) as lake:
        if "insider_transactions_replaced" not in lake.tables():
            err_console.print("[red]the lake is not migrated:[/red] run `stonks db init`")
            raise typer.Exit(code=ExitCode.USAGE)
        try:
            found = phase_preview(lake, phase)
        except ValueError as exc:
            err_console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=ExitCode.USAGE) from exc
    print_preview({"phase": phase, **asdict(found)}, as_json=as_json)


def print_preview(view: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print_json(view)
        return
    if not view["units"]:
        console.print(f"{view['phase']}: nothing to read again")
        return
    console.print(
        f"{view['phase']}: {view['rows']:,} stored rows of {view['units']:,} tickers to read "
        f"again, at least {view['requests']:,} requests, about {view['hours']:,} hours"
    )


@app.command("failed")
def failed(
    phases: str | None = _PHASES,
    limit: int = typer.Option(50, "--limit", min=1, help="how many to show"),
    as_json: bool = JSON_FLAG,
) -> None:
    """The units given up on, each with its last error."""
    settings = _settings()
    sqlite, state = _state(settings)
    try:
        units, total = state.failed_units(split_csv(phases) or None, limit=limit)
    finally:
        sqlite.close()
    if as_json:
        print_json({"total": total, "units": units})
        return
    if not units:
        console.print("no failed units")
        return
    table = Table(title=f"failed units ({len(units)} of {total:,})")
    for column in ("phase", "unit", "attempts", "failed at (UTC)", "error"):
        table.add_column(column)
    for u in units:
        when = f"{u.failed_at:%Y-%m-%d %H:%M}"
        table.add_row(u.phase, u.key, str(u.attempts), when, escape(u.error or ""))
    console.print(table)


@app.command("retry")
def retry(phases: str | None = _PHASES, reason: str = _REASON) -> None:
    """Give failed units a fresh set of attempts. A running backfill gets to
    them by itself, else they wait for the next run. Audited with the shell
    user and the reason (REQ-DATA-GOV-3)."""
    from stonks.accounts.audit import AuditLog

    if not reason.strip():
        err_console.print("[red]--reason must say why[/red]")
        raise typer.Exit(code=ExitCode.USAGE)
    settings = _settings()
    wanted = split_csv(phases) or None
    sqlite, state = _state(settings)
    try:
        with sqlite.transaction():
            count = state.retry_failed(wanted)
            AuditLog(sqlite).record(
                shell_actor_name(),
                "backfill.retry",
                "backfill",
                details={"phases": wanted, "units": count, "reason": reason.strip()},
            )
    finally:
        sqlite.close()
    console.print(f"{count} failed units will be tried again")
