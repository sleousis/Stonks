"""``stonks raw-trades``: raw trades and quotes of a few chosen tickers
(docs/raw-trades.md, REQ-LEAD-TICK-1, -2). Mounted by :mod:`stonks.cli`.

The store is a folder of files, so these commands also work while ``stonks
serve`` runs. A plan then guesses the size, because the app holds the stored
volumes. What the price stream keeps is set with ``stonks settings set
raw_trades.keep true`` and ``raw_trades.tickers``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

import typer
from rich.table import Table

from stonks import cli_common
from stonks.cli_common import JSON_FLAG, console, err_console, print_json, shell_principal

app = typer.Typer(help="Raw trades and quotes of a few chosen tickers", no_args_is_help=True)

Day = Annotated[datetime, typer.Option(formats=["%Y-%m-%d"])]


def _service() -> Any:
    from stonks.app.raw_trades import RawTradeService

    return RawTradeService(cli_common.shell_context(migrate_state=False))


def _asked(ticker: str, start: datetime, end: datetime) -> Any:
    from stonks.app.raw_trades import RawTradesRange

    return RawTradesRange(ticker=ticker, start=start.date(), end=end.date())


def _size(count: float) -> str:
    return f"{count / 1e9:.2f} GB" if count >= 1e8 else f"{count / 1e6:.1f} MB"


def _minutes(seconds: float) -> str:
    return f"{seconds / 60:.0f} minutes" if seconds >= 90 else f"{seconds:.0f} seconds"


@app.command("status")
def status(as_json: bool = JSON_FLAG) -> None:
    """What is stored, against the limits."""
    view = _service().view(shell_principal())
    if as_json:
        print_json(view.model_dump(mode="json"))
        return
    console.print(
        f"{view.state}: {view.days} of {view.max_days} days, "
        f"{_size(view.bytes)} of {view.max_gb:g} GB, "
        f"tickers {', '.join(view.tickers) or 'none'}",
        markup=False,
    )
    if not view.contents:
        return
    table = Table("day", "ticker", "trades", "quotes", "from")
    for row in view.contents:
        table.add_row(
            row.day.isoformat(),
            row.ticker,
            f"{row.trades:,}",
            f"{row.quotes:,}",
            "data vendor" if row.fetched else "price stream",
        )
    console.print(table)


def _show_plan(plan: Any) -> None:
    held = f" ({plan.held} more are here already)" if plan.held else ""
    console.print(
        f"{plan.ticker}: {plan.days} trading days{held}, {plan.calls} calls of the data plan, "
        f"about {plan.trades:,} trades, {_size(plan.bytes)} and {_minutes(plan.seconds)}",
        markup=False,
    )
    if plan.days_without_volume:
        console.print(
            f"{plan.days_without_volume} days have no stored volume, so their size is a guess"
        )


@app.command("plan")
def plan(ticker: str, start: Day, end: Day, as_json: bool = JSON_FLAG) -> None:
    """What fetching past US trades takes. Fetches nothing."""
    from stonks.app.errors import AppError

    try:
        found = _service().plan(shell_principal(), _asked(ticker, start, end))
    except AppError as exc:
        err_console.print(str(exc), markup=False)
        raise typer.Exit(1) from None
    if as_json:
        print_json(found.model_dump(mode="json"))
        return
    _show_plan(found)
    if found.refused:
        err_console.print(found.refused, markup=False)
        raise typer.Exit(1)


@app.command("fetch")
def fetch(
    ticker: str,
    start: Day,
    end: Day,
    yes: bool = typer.Option(False, "--yes", help="do not ask first"),
) -> None:
    """Fetch past US trades, after showing what it takes."""
    from stonks.app.errors import AppError

    service, asked = _service(), _asked(ticker, start, end)
    try:
        found = service.plan(shell_principal(), asked)
        _show_plan(found)
        if found.refused:
            err_console.print(found.refused, markup=False)
            raise typer.Exit(1)
        if not found.days:
            console.print("every day of this range is already here")
            return
        if not yes and not typer.confirm("Fetch it now?"):
            raise typer.Exit(1)
        result = service.run(asked)
    except AppError as exc:
        err_console.print(str(exc), markup=False)
        raise typer.Exit(1) from None
    console.print(f"{result.days} days, {result.trades:,} trades in {_minutes(result.seconds)}")
    for word, days in (("no trades on", result.empty), ("failed on", result.failed)):
        if days:
            console.print(f"{word} {', '.join(d.isoformat() for d in days)}")
    if result.stopped:
        err_console.print(result.stopped, markup=False)
    if result.stopped or result.failed:
        raise typer.Exit(1)
