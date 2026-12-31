"""How every command that loads data runs (REQ-API-CLI-10).

A command decorated with :func:`loads_data` turns its options into
:class:`~stonks.app.ingest.IngestRequest` objects and does nothing else.
The rules of a request (dates, tickers, countries) are the request's own.
With the lake free the requests run here through
:class:`~stonks.app.ingest.IngestRuns`, the code behind the app's ingest
job. While the app holds the lake the same requests go to its route."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import typer
from pydantic import ValidationError as InvalidRequest
from rich.table import Table

from stonks.cli_common import ExitCode, console, err_console, shell_reason
from stonks.cli_forward import RunningApp, through_app
from stonks.core.progress import counted

if TYPE_CHECKING:  # loaded when a command runs: every command imports this module
    from stonks.app.ingest import IngestRequest, IngestResultView, IngestRuns
    from stonks.core.interval import Interval
    from stonks.options.ingest import OptionIngestResult

INGEST_ROUTE = "/api/ingest/runs"

#: What a command returns.
type Requests = IngestRequest | list[IngestRequest]


def ingest_request(**fields: Any) -> IngestRequest:
    """The request of the options that were given. What it refuses is a
    usage error (exit 2)."""
    from stonks.app.ingest import IngestRequest

    try:
        return IngestRequest(**{k: v for k, v in fields.items() if v is not None})
    except InvalidRequest as exc:
        said = []
        for error in exc.errors():
            field = ".".join(str(part) for part in error["loc"])
            text = error["msg"].removeprefix("Value error, ")
            said.append(f"{field}: {text}" if field else text)
        raise typer.BadParameter("; ".join(said)) from None


def loads_data(
    what: str, *, audit: str | None = "ingest.start"
) -> Callable[[Callable[..., Requests]], Callable[..., None]]:
    """Run the requests the command returns, here or in the app. ``what``
    names the work in the app's answer, with ``{kind}`` for the request's
    kind."""

    def wrap(command: Callable[..., Requests]) -> Callable[..., None]:
        def requests(options: dict[str, Any]) -> list[IngestRequest]:
            made = command(**options)
            return made if isinstance(made, list) else [made]

        @functools.wraps(command)
        def here(**options: Any) -> None:
            _run(requests(options))

        def there(app: RunningApp, **options: Any) -> None:
            for request in requests(options):
                body = request.model_dump(mode="json", exclude_unset=True)
                name = what.format(kind=request.kind)
                app.job(INGEST_ROUTE, {**body, "reason": shell_reason()}, what=name)

        return through_app(there, audit=audit)(here)

    return wrap


def _run(requests: list[IngestRequest]) -> None:
    from stonks import cli
    from stonks.app.context import AppContext
    from stonks.app.ingest import IngestRuns, uses_source
    from stonks.app.ingest_kinds import IngestTold

    settings = cli._settings()
    # Built first: a source with no key is said before the lake opens.
    source = next((cli._build_source(settings, r.source) for r in requests if uses_source(r)), None)
    context = AppContext(settings, source_factory=(lambda: source) if source else None)
    try:
        context.start(need_lake=True)  # ``LakeLocked`` before anything is written
        runs = IngestRuns(context, told=IngestTold(**_TOLD))
        views = [_load(runs, request) for request in requests]
    finally:
        context.close()
    fail_when_nothing_worked(views)


def _load(runs: IngestRuns, request: IngestRequest) -> IngestResultView:
    from stonks.app.errors import AppError
    from stonks.ingest.sources.base import DataSourceError

    try:
        view = runs.run(request)
    except AppError as exc:
        raise typer.BadParameter(str(exc)) from None
    except DataSourceError as exc:
        if request.exchange is None:
            raise
        raise typer.BadParameter(
            f"source {request.source!r} cannot list tickers for {request.exchange!r} ({exc}); "
            "pass --tickers explicitly"
        ) from exc
    if request.kind == "fx" and not request.pairs and not view.tickers_ok + view.tickers_failed:
        console.print("no exchange rate needed: every holding is in its base currency")
    return view


def fail_when_nothing_worked(views: list[IngestResultView]) -> None:
    """Exit 1 when every ticker of every run failed (REQ-API-CLI-3), the
    rule that also fails the app's ingest job. A partly failed update exits 0
    and its line has the counts."""
    if any(v.tickers_failed for v in views) and not any(v.tickers_ok for v in views):
        raise typer.Exit(ExitCode.FAILED)


# ---- what a run says as it goes -------------------------------------------------------


def _print_result(result: Any) -> None:
    if result.kind == "options":
        _print_options(result)
        return
    color = {"ok": "green", "partial": "yellow", "error": "red"}.get(result.status, "white")
    console.print(
        f"[{color}]run #{result.run_id} — kind={result.kind} status={result.status} "
        f"ok={result.tickers_ok} failed={result.tickers_failed}[/{color}]"
    )


def _print_options(result: OptionIngestResult) -> None:
    if result.refused:
        err_console.print(
            f"[yellow]options ingest #{result.run_id} did not start: "
            f"{next(iter(result.failed.values()), '')}[/yellow]"
        )
        return
    console.print(
        f"options ingest #{result.run_id}: {result.status}, {result.rows} quotes, "
        f"ok {len(result.ok)}, failed {len(result.failed)}"
    )
    for underlying, error in result.failed.items():
        err_console.print(f"  [red]{underlying}[/red] {error}")
        if underlying in result.resume:
            err_console.print(f"    stored in part, go on with --since {result.resume[underlying]}")


def _print_derived(ticker: str, source: Interval, target: Interval, rows: int) -> None:
    console.print(f"[green]{ticker}[/green] {source.code} → {target.code}  +{rows} rows")


def _print_audit(counts: dict[str, int]) -> None:
    if not counts:
        console.print("statement audit: [green]no flags[/green]")
        return
    table = Table(title=f"statement audit: {counted(sum(counts.values()), 'flag')}")
    for col in ("check", "flags"):
        table.add_column(col)
    for check_id, n in sorted(counts.items()):
        table.add_row(check_id, str(n))
    console.print(table)


#: The fields of :class:`~stonks.app.ingest_kinds.IngestTold`.
_TOLD: dict[str, Callable[..., None]] = {
    "step": lambda line: err_console.print(f"[bold]→ {line}[/bold]"),
    "result": _print_result,
    "problem": lambda line: err_console.print(line, style="red", markup=False),
    "derived": _print_derived,
    "audited": _print_audit,
}
