"""``stonks cash-flows``: deposits and withdrawals of a portfolio.

Mounted by :mod:`stonks.cli`. Runs as the operator (``service:cli``, any
portfolio, ``--portfolio`` required) unless ``--user`` names a user, who
then acts on their own portfolios only."""

from __future__ import annotations

from datetime import date
from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_common import JSON_FLAG, call, console, print_json
from stonks.cli_forward import through_app

app = typer.Typer(help="Deposits and withdrawals of a portfolio", no_args_is_help=True)

_USER = typer.Option(
    None, "--user", help="act as this user (email or id); default: the operator (service:cli)"
)
_PORTFOLIO = typer.Option(
    None, "--portfolio", help="portfolio id; default: the default book (or the user's own)"
)


def _service() -> tuple[Any, Any]:
    from stonks.app.cash_flows import CashFlowService

    return cli_common.service(CashFlowService)


def _target(context: Any, user: str | None, portfolio: str | None) -> tuple[Any, str]:
    from stonks.cli import _halt_scope
    from stonks.cli_tca import _portfolio

    scope = _halt_scope(context, user)
    return scope, _portfolio(context, scope, portfolio)


@app.command("record")
@through_app(app_writes.cash_flows_record)
def record(
    kind: str = typer.Option(..., "--kind", help="deposit | withdrawal"),
    amount: float = typer.Option(..., "--amount", help="a positive amount"),
    currency: str | None = typer.Option(
        None, "--currency", help="currency of the amount; default the portfolio's base currency"
    ),
    on: str | None = typer.Option(None, "--date", help="YYYY-MM-DD; default today"),
    note: str | None = typer.Option(None, "--note"),
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
) -> None:
    """Record a deposit or a withdrawal. It moves the simulated book's cash."""
    from stonks.app.cash_flows import CashFlowCreate

    context, service = _service()
    scope, pid = _target(context, user, portfolio)
    try:
        body = CashFlowCreate(
            kind=kind,  # type: ignore[arg-type]
            amount=amount,
            currency=currency.upper() if currency else None,
            flow_date=date.fromisoformat(on) if on else None,
            note=note,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    view = call(lambda: service.record(scope, pid, body))
    paid = _paid(view)
    console.print(
        f"recorded {view.kind} of {view.amount:,.2f} {view.currency}"
        + (f" ({paid})" if paid else "")
        + f" on {view.flow_date} ({pid})"
    )


def _paid(view: Any) -> str:
    """``500.00 EUR at 1.1``, or nothing for a flow in the base currency."""
    if view.original_amount is None:
        return ""
    return f"{view.original_amount:,.2f} {view.original_currency} at {view.fx_rate:g}"


@app.command("reverse")
def reverse(
    flow_id: int = typer.Argument(..., help="the id `stonks cash-flows list` shows"),
    note: str | None = typer.Option(None, "--note", help="why it was a mistake"),
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
) -> None:
    """Correct a deposit or withdrawal recorded by mistake: a linked entry of
    today takes it back, and the first entry stays."""
    from stonks.app.cash_flows import CashFlowReverse

    context, service = _service()
    scope, pid = _target(context, user, portfolio)
    view = call(lambda: service.reverse(scope, pid, flow_id, CashFlowReverse(note=note)))
    console.print(
        f"entry {flow_id} corrected by a {view.kind} of {view.amount:,.2f} on {view.flow_date} ({pid})"
    )


@app.command("list")
def list_flows(
    portfolio: str | None = _PORTFOLIO, user: str | None = _USER, as_json: bool = JSON_FLAG
) -> None:
    """Every deposit and withdrawal of a portfolio, oldest first."""
    context, service = _service()
    scope, pid = _target(context, user, portfolio)
    flows = call(lambda: service.list(scope, pid))
    if as_json:
        print_json(flows)
        return
    if not flows:
        console.print("no deposits or withdrawals")
        return
    table = Table(title=f"cash flows ({pid})")
    columns = ("id", "date", "kind", "amount", "currency", "paid", "source", "corrects")
    for col in (*columns, "corrected by", "note"):
        table.add_column(col)
    for f in flows:
        table.add_row(
            str(f.id or ""),
            f.flow_date.isoformat(),
            f.kind,
            f"{f.amount:,.2f}",
            f.currency,
            _paid(f),
            f.source,
            str(f.reverses_id or ""),
            str(f.reversed_by or ""),
            f.note or "",
        )
    console.print(table)
