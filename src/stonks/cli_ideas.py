"""``stonks ideas``: the built-in ideas and their stored results
(REQ-LEAD-IDEA-1, -2).

``list`` shows each idea with its family, source, the market it fails in
and how it stands. ``check`` is the build check (``--strict`` also refuses a
missing result). ``run`` puts ideas through the full robustness preset at
real costs and stores each result. It needs a lake no other process writes:
while the app holds the live lake, give ``--lake`` a copy, such as one that
``stonks backup backup`` made.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import typer

from stonks.cli_common import JSON_FLAG, print_json
from stonks.ideas import (
    IDEA_COST_MODEL,
    RESULTS_DIR,
    builtin_ideas,
    check_ideas,
    load_results,
    standing,
)

app = typer.Typer(help="Built-in ideas and their stored results", no_args_is_help=True)


def _iso_date(value: str) -> str:
    """A malformed date is a usage error at parse time, never a traceback."""
    try:
        date.fromisoformat(value)
    except ValueError:
        raise typer.BadParameter(f"expected a date in YYYY-MM-DD format, got {value!r}") from None
    return value


@app.command("list")
def list_ideas(as_json: bool = JSON_FLAG) -> None:
    """Every built-in idea, in catalogue order, with how it stands."""
    results = load_results()
    if as_json:
        rows = []
        for idea in builtin_ideas():
            s = standing(idea, results.get(idea.id))
            rows.append(
                {
                    "id": idea.id,
                    "family": idea.family,
                    "title": idea.title,
                    "source": idea.source,
                    "fails_in": idea.fails_in,
                    "state": s.state,
                    "failed": s.failed,
                    "checked_on": s.checked_on,
                }
            )
        print_json(rows)
        return
    for idea in builtin_ideas():
        s = standing(idea, results.get(idea.id))
        line = f"{idea.id} [{idea.family}] {idea.title}: {s.words}"
        if s.checked_on is not None:
            line += f" (checked {s.checked_on.isoformat()})"
        typer.echo(line)
        if s.failed:
            typer.echo(f"  failed: {', '.join(s.failed)}")
        typer.echo(f"  source: {idea.source}")
        typer.echo(f"  fails in: {idea.fails_in}")


@app.command("check")
def check(
    strict: bool = typer.Option(False, "--strict", help="a missing result is an error too"),
) -> None:
    """The build check: no hidden failure, no stale, partial or cost-free result."""
    report = check_ideas(builtin_ideas(), load_results(), strict=strict)
    for issue in report.warnings:
        typer.echo(f"warning [{issue.code}] {issue.message}")
    for issue in report.errors:
        typer.echo(f"error [{issue.code}] {issue.message}", err=True)
    if report.errors:
        raise typer.Exit(1)
    typer.echo(f"{len(builtin_ideas())} ideas checked")


@app.command("run")
def run(
    start: str = typer.Option(..., help="first day of the test, YYYY-MM-DD", callback=_iso_date),
    end: str = typer.Option(..., help="last day of the test, YYYY-MM-DD", callback=_iso_date),
    ids: str = typer.Option("", help="comma separated idea ids, all when empty"),
    lake: str = typer.Option("", help="a lake copy to read, the configured lake when empty"),
    out: str = typer.Option(
        "", help="where the results are written, the shipped folder when empty"
    ),
) -> None:
    """Run ideas through the full robustness preset at real costs and store
    each result. Nothing is registered."""
    from stonks.cli import _settings

    settings = _settings()
    wanted = {i.strip() for i in ids.split(",") if i.strip()}
    ideas = [i for i in builtin_ideas() if not wanted or i.id in wanted]
    unknown = wanted - {i.id for i in ideas}
    if unknown:
        raise typer.BadParameter(f"unknown ideas: {', '.join(sorted(unknown))}", param_hint="--ids")
    start_d, end_d = date.fromisoformat(start), date.fromisoformat(end)
    lake_path = Path(lake) if lake else Path(settings.lake.path)
    _run_ideas(settings, ideas, start_d, end_d, lake_path, Path(out) if out else RESULTS_DIR)


def _run_ideas(
    settings: Any, ideas: list[Any], start: date, end: date, lake_path: Path, out: Path
) -> None:
    from stonks.app.lab import execute_lab_run
    from stonks.cli import _cli_lockbox, _parallel_settings
    from stonks.ideas import idea_request, result_from_view, save_result
    from stonks.lab.catalog import load_strategy_class
    from stonks.lab.manifest import git_info
    from stonks.store.lake import DuckDBLake, LakeLocked
    from stonks.store.state import SqliteState

    _cli_lockbox(settings, end, None)  # a window into the lockbox is refused
    try:
        lake = DuckDBLake(lake_path)
    except LakeLocked:
        typer.echo(
            "the app holds this lake: give --lake a copy (stonks backup backup makes one)",
            err=True,
        )
        raise typer.Exit(2) from None
    sha = git_info().get("git_sha")
    state = SqliteState(settings.state.path)
    failed: list[str] = []
    try:
        state.migrate()
        for idea in ideas:
            request = idea_request(idea, start=start, end=end)
            cls = load_strategy_class(idea.strategy)
            try:
                execution = execute_lab_run(
                    settings,
                    cls,
                    request,
                    lake=lake,
                    state=state,
                    fixed_params=dict(idea.params),
                    parallel=_parallel_settings(settings, None),
                )
            except Exception as exc:  # one idea's failure never stops the rest
                failed.append(idea.id)
                typer.echo(f"{idea.id}: did not run ({exc})", err=True)
                continue
            result = result_from_view(
                idea, execution.view(), cost_model=IDEA_COST_MODEL, git_sha=sha
            )
            save_result(result, out)
            typer.echo(f"{idea.id}: {standing(idea, result).words}")
    finally:
        lake.close()
        state.close()
    if failed:
        raise typer.Exit(1)
