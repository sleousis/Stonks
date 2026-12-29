"""``stonks futures``: paper futures (REQ-LEAD-FUT-4, docs/futures.md).

Mounted by :mod:`stonks.cli`. Runs as the operator unless ``--user`` names a
user, who then acts on their own portfolios only. While the app holds the
lake, each command goes through the app's own route."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from typing import Any

import typer
from pydantic import ValidationError
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_common import JSON_FLAG, call, console, parse_day, print_json
from stonks.cli_forward import through_app

app = typer.Typer(help="Paper futures: contracts, prices and the roll", no_args_is_help=True)

_USER = typer.Option(None, "--user", help="act as this user (email or id); default: the operator")
_PORTFOLIO = typer.Option(..., "--portfolio", help="a simulated portfolio")
_FILE = typer.Argument(..., exists=True, dir_okay=False, readable=True)


def _service() -> tuple[Any, Any]:
    from stonks.app.futures import FuturesService

    return cli_common.service(FuturesService, migrate_lake=True)


def read_rows(file: Path) -> list[dict[str, str]]:
    """The rows of a CSV file with a header. Empty cells are left out."""
    with file.open(encoding="utf-8-sig", newline="") as fh:
        rows = [
            {k: v.strip() for k, v in r.items() if k and v and v.strip()}
            for r in csv.DictReader(fh)
        ]
    rows = [r for r in rows if r]
    if not rows:
        raise typer.BadParameter("the file has no rows", param_hint="FILE")
    return rows


def checked(model: Any, **fields: Any) -> Any:
    """``model(**fields)``, a refusal naming the first bad value."""
    try:
        return model(**fields)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise typer.BadParameter(f"{where}: {first['msg']}") from None


@app.command("contracts")
def contracts(as_json: bool = JSON_FLAG) -> None:
    """The stored contracts and what each one still lacks."""
    _, service = _service()
    rows = call(lambda: service.contracts(cli_common.shell_scope()))
    if as_json:
        print_json(rows)
        return
    table = Table("contract", "root", "currency", "first notice", "last trade", "missing")
    for c in rows:
        table.add_row(
            c.symbol,
            c.root,
            c.currency or "",
            str(c.first_notice or ""),
            str(c.last_trade or ""),
            ", ".join(c.missing),
        )
    console.print(table)


@app.command("import-contracts")
@through_app(app_writes.futures_import_contracts)
def import_contracts(file: Path = _FILE) -> None:
    """Store contract terms from a CSV with the columns symbol, root,
    exchange, multiplier, tick_size, currency, session, first_notice,
    last_trade, settlement and initial_margin."""
    from stonks.app.futures import FuturesContractsImport

    body = checked(FuturesContractsImport, contracts=read_rows(file))
    _, service = _service()
    out = call(lambda: service.store_contracts(cli_common.shell_scope(), body))
    console.print(f"stored contracts: {out.stored}")


@app.command("import-prices")
@through_app(app_writes.futures_import_prices)
def import_prices(file: Path = _FILE) -> None:
    """Store daily closes from a CSV with the columns symbol, day and close."""
    from stonks.app.futures import FuturesPricesImport

    body = checked(FuturesPricesImport, prices=read_rows(file))
    _, service = _service()
    out = call(lambda: service.store_prices(cli_common.shell_scope(), body))
    console.print(f"stored prices: {out.stored}")


@app.command("open")
def open_book(
    portfolio: str = _PORTFOLIO,
    cash: float = typer.Option(..., "--cash", help="paper money, in the portfolio's currency"),
    user: str | None = _USER,
) -> None:
    """Start a paper futures book on a simulated portfolio."""
    from stonks.app.futures import FuturesBookOpen, FuturesService
    from stonks.cli import _halt_scope

    context, service = cli_common.service(FuturesService)
    scope = _halt_scope(context, user)
    body = checked(FuturesBookOpen, cash=cash)
    _show(call(lambda: service.open(scope, portfolio, body)))


@app.command("hold")
@through_app(app_writes.futures_hold)
def hold(
    symbol: str = typer.Argument(..., help="a stored contract, e.g. MESH27"),
    weight: float = typer.Option(..., "--weight", help="share of the book, -1 to 1, 0 closes"),
    portfolio: str = _PORTFOLIO,
    user: str | None = _USER,
) -> None:
    """Hold a share of the book in one contract, by full contract value."""
    from stonks.app.futures import FuturesHold
    from stonks.cli import _halt_scope

    body = checked(FuturesHold, symbol=symbol, weight=weight)
    context, service = _service()
    scope = _halt_scope(context, user)
    _show(call(lambda: service.hold(scope, portfolio, body)))


@app.command("show")
def show(portfolio: str = _PORTFOLIO, user: str | None = _USER, as_json: bool = JSON_FLAG) -> None:
    """What a book holds, its costs and the rolls that did not finish."""
    from stonks.app.futures import FuturesService
    from stonks.cli import _halt_scope

    context, service = cli_common.service(FuturesService)
    scope = _halt_scope(context, user)
    view = call(lambda: service.book(scope, portfolio))
    if as_json:
        print_json(view)
        return
    _show(view)


@app.command("run")
@through_app(app_writes.futures_run)
def run(
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD; default today"),
) -> None:
    """Mark every book and roll what is due now, like the daily job."""
    day: date | None = parse_day(as_of, "--as-of")
    _, service = _service()
    out = call(lambda: service.run_view(cli_common.shell_scope(), day))
    console.print(
        f"{out.as_of}: books {out.books}, rolled {out.rolled}, closed {out.closed}, "
        f"failed {out.failed + out.broken}"
    )


def _show(view: Any) -> None:
    console.print(
        f"{view.portfolio_id}: {view.value:,.2f} {view.currency} of paper money, "
        f"trade cost {view.trade_cost:,.2f}, roll cost {view.roll_cost:,.2f}"
    )
    table = Table("contract", "quantity", "last price")
    for p in view.positions:
        table.add_row(p.symbol, str(p.quantity), f"{p.last_price:,.4f}")
    if view.positions:
        console.print(table)
    for a in view.alerts:
        console.print(f"{a.day}: {a.detail}")
    for note in view.notes:
        console.print(note)
