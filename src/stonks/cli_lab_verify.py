"""``stonks lab verify [TARGET ...]``: rerun lab results from their stored
manifests and report whether they moved (roadmap 23.9).

Mounted on the ``lab`` group by :mod:`stonks.cli`. Runs in this process
through ``app.lab_verify.LabVerifyService``, like the API job. Exit code 1
when any result moved.
"""

from __future__ import annotations

import json
from typing import Any

import typer
from rich.console import Console

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_forward import through_app
from stonks.core.progress import counted


def _service() -> Any:
    from stonks.app.lab import lab_objectives
    from stonks.app.lab_verify import LabVerifyService

    return cli_common.service(
        lambda context: LabVerifyService(context, objectives=lab_objectives())
    )[1]


def _num(value: float | None) -> str:
    return "-" if value is None else f"{value:.4f}"


def _pass(value: bool | None) -> str:
    return "-" if value is None else "pass" if value else "fail"


def register(app: typer.Typer) -> None:
    """Add ``verify`` to the ``lab`` group."""

    @app.command("verify")
    @through_app(app_writes.lab_verify)
    def verify(
        targets: list[str] = typer.Argument(  # noqa: B008
            None, help="lab run ids or strategy ids (default: every strategy of \\[lab.verify])"
        ),
        tolerance: float | None = typer.Option(
            None, "--tolerance", min=0.0, help="allowed score drift (\\[lab.verify] tolerance)"
        ),
        alert: bool = typer.Option(False, "--alert", help="raise an operator alert on a move"),
        snapshot: bool = typer.Option(
            False,
            "--snapshot",
            help="rescore strategies on their kept lake snapshot, not today's lake",
        ),
        suite: bool = typer.Option(
            False, "--suite", help="also rerun every robustness test and report flips (slow)"
        ),
        as_json: bool = typer.Option(False, "--json", help="print the result as JSON"),
    ) -> None:
        """Rerun lab results from their stored manifests and report drift."""
        from stonks.app.errors import AppError
        from stonks.app.lab_verify import VerifyRequest

        console = Console()
        try:
            result = _service().verify(
                VerifyRequest(
                    targets=list(targets or []),
                    tolerance=tolerance,
                    alert=alert,
                    on_snapshot=snapshot,
                    suite=suite,
                )
            )
        except AppError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from None
        if as_json:
            typer.echo(json.dumps(result.model_dump(mode="json"), indent=2))
        else:
            for r in result.reports:
                if r.code_note:  # said first, the rerun still ran (REQ-LAB-REPRO-10)
                    console.print(f"[yellow]{r.code_note}[/yellow]")
                if r.snapshot:
                    console.print(f"on the snapshot kept at promotion ({r.snapshot})")
                verdict = "[red]MOVED[/red]" if r.moved else "[green]same[/green]"
                console.print(
                    f"{r.target} ({r.kind}, {r.objective or '-'}): {verdict}  "
                    f"stored={_num(r.stored_score)} now={_num(r.current_score)} "
                    f"tolerance={r.tolerance:g}"
                )
                if r.data_changed:
                    shown = ", ".join(r.changed_tickers[:10])
                    console.print(
                        f"  data changed for {counted(len(r.changed_tickers), 'ticker')}: {shown}"
                    )
                if r.restated_tickers:
                    shown = ", ".join(r.restated_tickers[:10])
                    console.print(f"  statements restated for: {shown}")
                if r.config_changed:
                    console.print("  the config changed since the run")
                if r.universe_changed:
                    shown = ", ".join(r.universe_changed_tickers[:10])
                    console.print(f"  the universe's membership changed since the run: {shown}")
                if r.restored_since_run:
                    console.print(f"  data restored from {r.restored_since_run} since the run")
                if r.run_on_restored_lake:
                    console.print(f"  the run read data restored from {r.run_on_restored_lake}")
                for c in r.suite:
                    if c.changed:
                        was, now = _pass(c.stored_passed), _pass(c.current_passed)
                        console.print(f"  [red]{c.test_id}: {was} -> {now}[/red]")
                    elif c.note:
                        console.print(f"  {c.test_id}: not compared, {c.note}")
                if r.suite_checked and r.suite and not r.suite_changed:
                    console.print(f"  every robustness test came out the same ({len(r.suite)})")
                if r.error:
                    console.print(f"  [yellow]{r.error}[/yellow]")
            console.print(f"{result.checked} checked, {len(result.moved)} moved")
        if result.moved:
            raise typer.Exit(code=1)
