"""``stonks retention`` and ``stonks data quarantine``: the retention table
and job (docs/retention.md), and quarantined bars (REQ-DATA-QUAL-12). They
open the stores in this process: stop ``stonks serve`` first, or use the
API (``POST /api/ops/retention``, ``POST /api/data/quarantine/{id}/release``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_common import JSON_FLAG, console, print_json
from stonks.cli_forward import through_app

retention_app = typer.Typer(
    help="How long records are kept (docs/retention.md)", no_args_is_help=True
)
data_app = typer.Typer(help="Data rules: quarantined bars and price sources", no_args_is_help=True)
quarantine_app = typer.Typer(help="Bars the data checks kept out", no_args_is_help=True)
data_app.add_typer(quarantine_app, name="quarantine")
source_app = typer.Typer(help="Move a ticker to another price source", no_args_is_help=True)
data_app.add_typer(source_app, name="source")


def _context() -> Any:
    """The app context. Nothing here migrates the state."""
    return cli_common.shell_context(migrate_state=False)


@retention_app.command("show")
def show(as_json: bool = JSON_FLAG) -> None:
    """Print the retention table with the current settings."""
    from stonks.app.data_rules import retention_table

    if as_json:
        print_json(retention_table(_context().settings))
        return
    table = Table("rule", "records", "kept", "removed by")
    for row in retention_table(_context().settings):
        table.add_row(row.rule, ", ".join(row.tables), row.keep, row.removed_by)
    console.print(table)


@retention_app.command("run")
@through_app(app_writes.retention_run)
def run(
    dry_run: bool = typer.Option(False, "--dry-run", help="count, change nothing"),
    reason: str | None = typer.Option(None, "--reason", help="why, kept in the audit log"),
) -> None:
    """Apply the retention table now, in this process."""
    from stonks.app.data_rules import RETENTION_ACTION, retention_details
    from stonks.cli_common import NO_REASON, audit_shell
    from stonks.retention.job import run_retention_job
    from stonks.store.lake import DuckDBLake

    settings = _context().settings
    with DuckDBLake(settings.lake.path) as lake:
        report = run_retention_job(settings, lake=lake, dry_run=dry_run)
    if not dry_run:
        details = {**retention_details(report), "reason": reason or NO_REASON}
        audit_shell(settings.state.path, RETENTION_ACTION, "retention", None, details)
    for o in report.outcomes:
        counts = ", ".join(f"{k} {v}" for k, v in o.counts.items())
        console.print(f"{o.rule:<24} {o.status:<8} {counts}{'  ' + o.error if o.error else ''}")
    if report.failed:
        raise typer.Exit(1)


@quarantine_app.command("list")
def quarantine_list(
    ticker: str | None = typer.Option(None, "--ticker"),
    released: bool = typer.Option(False, "--released", help="include released bars"),
    start: Annotated[
        datetime | None,
        typer.Option("--start", formats=["%Y-%m-%d"], help="bars of this day or later"),
    ] = None,
    end: Annotated[
        datetime | None,
        typer.Option("--end", formats=["%Y-%m-%d"], help="bars of this day or earlier"),
    ] = None,
    reason: str | None = typer.Option(None, "--reason", help="a reason code, e.g. price_spike"),
    limit: int = typer.Option(50, "--limit"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Quarantined bars, newest first."""
    from stonks.ingest.quality_config import QUARANTINE_REASONS
    from stonks.store.lake import DuckDBLake

    if reason is not None and reason not in QUARANTINE_REASONS:
        raise typer.BadParameter(f"use one of: {', '.join(QUARANTINE_REASONS)}")
    with DuckDBLake(_context().settings.lake.path, read_only=True) as lake:
        frame = lake.quarantined_bars(
            ticker=ticker,
            include_released=released,
            start=start.date() if start else None,
            end=end.date() if end else None,
            reason=reason,
            limit=limit,
        )
    if as_json:
        print_json(frame.to_dict("records"))
        return
    table = Table("id", "ticker", "bar", "interval", "close", "reasons", "released")
    for r in frame.to_dict("records"):
        table.add_row(
            str(r["id"]),
            str(r["ticker"]),
            str(r["timestamp"]),
            str(r["interval"]),
            str(r["close"]),
            str(r["reasons"]),
            "" if r["released_by"] is None else str(r["released_by"]),
        )
    console.print(table)


@quarantine_app.command("release")
@through_app(app_writes.quarantine_release)
def quarantine_release(
    bar_id: int = typer.Argument(..., help="the quarantined bar's id"),
    reason: str = typer.Option(..., "--reason", help="why, kept in the audit log"),
) -> None:
    """Write a quarantined bar into the bar store (the shell is admin)."""
    from stonks.app.data_rules import release_quarantined
    from stonks.app.errors import AppError

    if len(reason.strip()) < 3:
        raise typer.BadParameter("give a reason of at least 3 characters")
    try:
        view = release_quarantined(_context(), cli_common.shell_actor(), bar_id, reason.strip())
    except AppError as exc:
        raise typer.BadParameter(str(exc)) from None
    console.print(f"released {view.ticker} {view.timestamp} ({view.interval})")


# ---- a ticker's price source (REQ-DATA-LOSS-6) ------------------------------------------


def _said(view: Any) -> str:
    return (
        f"{view['ticker']} {view['from_source']} -> {view['to_source']}: {view['status']}"
        f" (number {view['id']}). {view['detail']}"
    )


@source_app.command("list")
def source_list(as_json: bool = JSON_FLAG) -> None:
    """Tickers that moved to another price source, or wait to, newest first."""
    from stonks.app.source_moves import SourceMoveService

    moves = SourceMoveService(_context()).list(cli_common.shell_principal())
    if as_json:
        print_json([m.model_dump(mode="json") for m in moves])
        return
    table = Table("id", "ticker", "from", "to", "status", "what the comparison found")
    for m in moves:
        table.add_row(str(m.id), m.ticker, m.from_source, m.to_source, m.status, m.detail)
    console.print(table)


@source_app.command("move")
@through_app(app_writes.source_move)
def source_move(
    ticker: str = typer.Argument(..., help="e.g. AAPL.US"),
    to_source: str = typer.Option(..., "--to", help="the new source, e.g. yahoo"),
    from_source: str = typer.Option("eodhd", "--from", help="the source it leaves"),
    reason: str = typer.Option(..., "--reason", help="why, kept in the audit log"),
) -> None:
    """Take a ticker's daily prices from another source from now on. The last
    60 shared sessions are compared first, and a difference holds the move."""
    from pydantic import ValidationError as BadRequest

    from stonks.app.errors import AppError
    from stonks.app.source_moves import SourceMoveRequest, SourceMoveService

    try:
        body = SourceMoveRequest(
            ticker=ticker, to_source=to_source, from_source=from_source, reason=reason
        )
        view = SourceMoveService(_context()).request(cli_common.shell_principal(), body)
    except BadRequest as exc:
        raise typer.BadParameter(exc.errors()[0]["msg"]) from None
    except AppError as exc:
        raise typer.BadParameter(str(exc)) from None
    console.print(_said(view.model_dump(mode="json")), markup=False)


@source_app.command("decide")
def source_decide(
    move_id: int = typer.Argument(..., help="the number `stonks data source list` shows"),
    decision: str = typer.Argument(..., help="approve | refuse | end"),
    reason: str = typer.Option(..., "--reason", help="why, kept in the audit log"),
) -> None:
    """Approve or refuse a held move, or end an active one."""
    from pydantic import ValidationError as BadRequest

    from stonks.app.errors import AppError
    from stonks.app.source_moves import SourceMoveDecision, SourceMoveService

    try:
        body = SourceMoveDecision.model_validate({"decision": decision, "reason": reason})
        view = SourceMoveService(_context()).decide(cli_common.shell_principal(), move_id, body)
    except BadRequest as exc:
        raise typer.BadParameter(exc.errors()[0]["msg"]) from None
    except AppError as exc:
        raise typer.BadParameter(str(exc)) from None
    console.print(_said(view.model_dump(mode="json")), markup=False)
