"""``stonks registry versions|version-history|candidates|retrain|swap-check|calibration|swap|reject|rollback``:
model versions under one strategy id (roadmap 22.6).

Mounted on the ``registry`` group by :mod:`stonks.cli`. Every command goes
through ``app.model_versions.ModelVersionService``, like the API and MCP.
A swap needs a passing swap check, or ``--override`` with a ``--reason`` of
at least 20 characters, and so does a rollback to the version the last swap
archived. Every change is logged under ``cli:<os user>``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_common import (
    JSON_FLAG,
    check_tickers,
    console,
    err_console,
    parse_day,
    print_json,
    split_csv,
)
from stonks.cli_forward import through_app
from stonks.core.progress import counted


def _service() -> Any:
    from stonks.app.model_versions import ModelVersionService

    return cli_common.service(ModelVersionService)[1]


def _actor() -> str:
    from stonks.cli import _cli_actor

    return _cli_actor()


def _run[T](fn: Callable[[], T]) -> T:
    """Service errors become a red line and exit code 1."""
    from stonks.app.errors import AppError
    from stonks.app.model_versions import SwapRefusedError

    try:
        return fn()
    except SwapRefusedError as exc:
        err_console.print(f"[red]swap refused: {exc}[/red]")
        for line in exc.failures:
            err_console.print(f"  - {line}")
        err_console.print(
            "See `stonks registry swap-check <id> <version>`, or pass --override with a "
            "--reason of at least 20 characters."
        )
        raise typer.Exit(code=1) from None
    except AppError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from None


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:+.2%}"


def _num(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def _lineage(view: Any) -> str:
    """The data hash and code of a version's fit, shortened."""
    lineage = view.lineage
    if lineage is None:
        return "-"
    data = (lineage.data_hash or "")[:12] or "?"
    code = (lineage.git_sha or "")[:10] or (lineage.source_hash or "")[:10] or "?"
    if lineage.git_dirty:
        code += "+"
    return f"data {data}\ncode {code}"


def register(app: typer.Typer) -> None:
    """Add the version commands to the ``registry`` group."""

    @app.command("versions")
    def versions(strategy_id: str, as_json: bool = JSON_FLAG) -> None:
        """A strategy's model versions: in use, candidates, archived, rejected, failed."""
        rows = _run(lambda: _service().list(strategy_id))
        if as_json:
            print_json(rows)
            return
        table = Table(title=f"model versions: {strategy_id}")
        for col in ("version", "status", "train window", "created", "by", "made from", "note"):
            table.add_column(col)
        for v in rows:
            window = f"{v.train_start} .. {v.train_end}" if v.train_end else "registered fit"
            note = v.error_detail or v.error or ""  # the shell is admin
            if v.can_roll_back:
                note = (note + " " if note else "") + "(rollback target)"
            table.add_row(
                str(v.version), v.status, window, v.created_at, v.created_by, _lineage(v), note
            )
        console.print(table)

    @app.command("version-history")
    def version_history(strategy_id: str, as_json: bool = JSON_FLAG) -> None:
        """The strategy's append-only version log, oldest first."""
        rows = _run(lambda: _service().history(strategy_id))
        if as_json:
            print_json(rows)
            return
        table = Table(title=f"version history: {strategy_id}")
        for col in ("when", "version", "kind", "change", "actor", "check", "reason"):
            table.add_column(col)
        for e in rows:
            check = "-" if e.check_passed is None else ("pass" if e.check_passed else "fail")
            if e.override:
                check += " (override)"
            table.add_row(
                e.created_at,
                str(e.version),
                e.kind,
                f"{e.from_status or '-'} → {e.to_status}",
                e.actor,
                check,
                e.reason,
            )
        console.print(table)

    @app.command("candidates")
    def candidates(as_json: bool = JSON_FLAG) -> None:
        """Every candidate version running as a test book."""
        rows = _run(lambda: _service().candidates())
        if as_json:
            print_json(rows)
            return
        if not rows:
            console.print("no candidate versions")
            return
        table = Table(title="candidate versions")
        for col in ("strategy", "version", "book", "train end", "created"):
            table.add_column(col)
        for v in rows:
            table.add_row(v.strategy_id, str(v.version), v.book_id, str(v.train_end), v.created_at)
        console.print(table)

    @app.command("retrain")
    @through_app(app_writes.registry_retrain)
    def retrain(
        strategy_ids: list[str] | None = typer.Argument(  # noqa: B008
            None, help="strategies to refit (default: every retrainable one)"
        ),
        as_of: str | None = typer.Option(
            None, "--as-of", help="last day of the training window (YYYY-MM-DD, default today)"
        ),
        force: bool = typer.Option(False, "--force", help="refit even when a recent fit exists"),
        tickers: str | None = typer.Option(
            None,
            "--tickers",
            callback=check_tickers,
            help="comma-separated tickers when the lab universe is unknown",
        ),
    ) -> None:
        """Refit strategies that learn from data into candidate versions.
        Nothing trades until a swap. While `stonks serve` runs, the app does
        it as a job."""
        from stonks.app.model_versions import RetrainRequest

        request = RetrainRequest(
            strategy_ids=list(strategy_ids) if strategy_ids else None,
            as_of=parse_day(as_of or None, "--as-of"),
            force=force,
            tickers=split_csv(tickers) if tickers else None,
        )
        result = _run(lambda: _service().retrain(request, actor=_actor()))
        table = Table(title=f"retrain up to {result.as_of}")
        for col in ("strategy", "status", "version", "detail"):
            table.add_column(col)
        for o in result.outcomes:
            table.add_row(
                o.strategy_id,
                o.status,
                "-" if o.version is None else str(o.version),
                o.detail or "",
            )
        console.print(table)
        console.print(
            f"{counted(result.candidates, 'candidate')}, {result.failed} failed, {result.skipped} skipped"
        )
        if result.failed:
            raise typer.Exit(code=1)

    @app.command("swap-check")
    def swap_check(strategy_id: str, version: int, as_json: bool = JSON_FLAG) -> None:
        """The swap check of a candidate against the version in use."""
        report = _run(lambda: _service().check(strategy_id, version))
        if as_json:
            print_json(report)
            if not report.passed:
                raise typer.Exit(code=1)
            return
        verdict = "[green]PASS[/green]" if report.passed else "[red]FAIL[/red]"
        console.print(
            f"{strategy_id} v{version} vs live v{report.live_version}: {verdict}  "
            f"days={report.days} candidate={_pct(report.candidate_return)} "
            f"live={_pct(report.live_return)}"
        )
        for c in report.checks:
            mark = "[green]ok[/green]" if c.passed else "[red]fail[/red]"
            console.print(f"  {mark} {c.name}: {c.detail}")
        if not report.passed:
            raise typer.Exit(code=1)

    @app.command("calibration")
    def calibration(strategy_id: str, version: int, as_json: bool = JSON_FLAG) -> None:
        """Calibration of a classifier version since its swap: Brier score and reliability."""
        view = _run(lambda: _service().calibration(strategy_id, version))
        if as_json:
            print_json(view)
            return
        if not view.n_resolved:
            console.print(
                f"{strategy_id} v{version}: {counted(view.n_forecasts, 'forecast')}, none resolved yet"
            )
            return
        console.print(
            f"{strategy_id} v{version}: {view.n_resolved} of {view.n_forecasts} resolved  "
            f"brier={view.brier:.4f} base rate brier={_num(view.brier_base_rate)} "
            f"skill={_num(view.skill)} ece={_num(view.ece)}"
        )
        table = Table("forecast", "count", "mean forecast", "happened")
        for b in view.bins:
            if b.count:
                table.add_row(
                    f"{b.lower:.1f}-{b.upper:.1f}",
                    str(b.count),
                    _num(b.mean_forecast),
                    _num(b.observed_rate),
                )
        console.print(table)

    @app.command("swap")
    def swap(
        strategy_id: str,
        version: int,
        reason: str = typer.Option(..., "--reason", help="why (logged)"),
        override: bool = typer.Option(
            False, "--override", help="swap without a passing check (needs --reason, >= 20 chars)"
        ),
    ) -> None:
        """Put a candidate version in use: the next trading run trades it. Audited."""
        view = _run(
            lambda: _service().swap(
                strategy_id, version, actor=_actor(), reason=reason, override=override
            )
        )
        console.print(f"[green]{strategy_id} v{view.version} is live[/green]")

    @app.command("reject")
    def reject(
        strategy_id: str,
        version: int,
        reason: str | None = typer.Option(None, "--reason", help="why (logged, required)"),
    ) -> None:
        """Drop a candidate version. Its test book stops."""
        _run(lambda: _service().reject(strategy_id, version, actor=_actor(), reason=reason))
        console.print(f"[yellow]{strategy_id} v{version} rejected[/yellow]")

    @app.command("rollback")
    def rollback(
        strategy_id: str,
        version: int,
        reason: str = typer.Option(..., "--reason", help="why (logged, >= 20 chars)"),
    ) -> None:
        """Put back the version the last swap archived, through the same logged swap."""
        view = _run(
            lambda: _service().rollback(strategy_id, version, actor=_actor(), reason=reason)
        )
        console.print(f"[green]{strategy_id} v{view.version} is live again[/green]")
