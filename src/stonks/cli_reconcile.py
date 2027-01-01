"""``stonks reconcile``: reconciliation of live portfolios against their
broker (roadmap 19.5).

Mounted by :mod:`stonks.cli`. The shell is the operator, so every
portfolio's reports are visible. ``run`` checks a portfolio listed on an IB
Gateway by hand (an ``adhoc`` report unless ``--kind`` says otherwise) and
acts on it like the scheduled checks: drift opens the ``broker_drift``
halt and pauses auto.
"""

from __future__ import annotations

import json
from typing import Any

import typer
from rich.table import Table

from stonks import cli_common
from stonks.cli_common import JSON_FLAG, console, err_console, print_json
from stonks.core.progress import counted
from stonks.execution.drift import DriftItem

app = typer.Typer(help="Reconcile live portfolios against their broker", no_args_is_help=True)

_STATUS_STYLE = {
    "clean": "green",
    "warn": "yellow",
    "drift": "red",
    "outage": "yellow",
    "fault": "red",
}


def _state() -> Any:
    from stonks.cli import _settings
    from stonks.store.state import SqliteState

    settings = _settings()
    state = SqliteState(settings.state.path)
    state.migrate()
    return settings, state


def _styled(status: str) -> str:
    style = _STATUS_STYLE.get(status, "white")
    return f"[{style}]{status}[/{style}]"


@app.command("list")
def list_cmd(
    portfolio: str | None = typer.Option(None, "--portfolio", help="one portfolio id"),
    limit: int = typer.Option(20, "--limit", min=1, max=500),
    as_json: bool = JSON_FLAG,
) -> None:
    """The latest reconcile reports, newest first."""
    from stonks.production.live.checks import list_reports

    _, state = _state()
    try:
        reports = list_reports(state, portfolio_ids=[portfolio] if portfolio else None, limit=limit)
    finally:
        state.close()
    if as_json:
        print_json(reports)
        return
    if not reports:
        console.print("no reconcile reports")
        return
    table = Table(title="reconcile reports")
    table.add_column("id", no_wrap=True)
    for col in ("portfolio", "kind", "day", "status", "items", "halt", "paused"):
        table.add_column(col)
    for r in reports:
        table.add_row(
            r.id,
            r.portfolio_id,
            r.kind,
            r.as_of.isoformat(),
            _styled(r.status),
            str(len(r.items)),
            f"#{r.halt_id}" if r.halt_id else "-",
            str(len(r.paused)),
        )
    console.print(table)


def _items_table(title: str, items: tuple[DriftItem, ...]) -> Table:
    table = Table(title=title)
    for col in (
        "kind",
        "key",
        "ours",
        "broker",
        "difference",
        "value",
        "cause",
        "material",
        "detail",
    ):
        table.add_column(col)
    for i in items:
        table.add_row(
            i.kind,
            i.key,
            "-" if i.ours is None else str(i.ours),
            "-" if i.broker is None else str(i.broker),
            "-" if i.difference is None else f"{i.difference:g}",
            "-" if i.value is None else f"{i.value:,.2f}",
            (i.cause or "unknown").replace("_", " "),
            "yes" if i.material else "no",
            i.detail,
        )
    return table


@app.command("show")
def show_cmd(
    report_id: str = typer.Argument(..., help="a report id (rec_...)"), as_json: bool = JSON_FLAG
) -> None:
    """One report: every unexplained item, what the check explained itself,
    and the owner's own positions and orders it kept apart."""
    from stonks.production.live.checks import get_report

    _, state = _state()
    try:
        report = get_report(state, report_id)
    finally:
        state.close()
    if report is None:
        err_console.print(f"[red]error[/red]: no reconcile report {report_id!r}")
        raise typer.Exit(code=1)
    if as_json:
        print_json(report)
        return
    console.print(
        f"{report.id}: {report.portfolio_id} {report.kind} check on {report.as_of} "
        f"at {report.taken_at}: {_styled(report.status)}"
    )
    if report.detail:
        console.print(f"broker: {report.detail}")
    if report.halt_id:
        console.print(f"broker_drift halt: #{report.halt_id}")
    if report.paused:
        console.print(f"auto paused: {', '.join(report.paused)}")
    if report.items:
        console.print(_items_table("unexplained", report.items))
    if report.explained:
        console.print(_items_table("explained", report.explained))
    external = dict(report.external)
    if external.get("positions") or external.get("orders"):
        console.print(f"external (the owner's own): {json.dumps(external, sort_keys=True)}")
    console.print(f"reconciliation: {json.dumps(dict(report.summary), sort_keys=True)}")


@app.command("run")
def run_cmd(
    portfolio: str = typer.Option(..., "--portfolio", help="a portfolio listed on a gateway"),
    kind: str = typer.Option("adhoc", "--kind", help="adhoc, sod, submit or eod"),
) -> None:
    """Check one live portfolio against its IB Gateway now. Exit code 1 on
    drift, an outage or a fault."""
    from stonks.production.corporate_actions import actions_reader
    from stonks.production.live.checks import check_kind, run_gateway_checks
    from stonks.store.lake import DuckDBLake

    try:
        which = check_kind(kind)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--kind") from None
    settings, state = _state()
    try:
        config = settings.brokers.ibkr
        if not any(portfolio in gw.portfolios for gw in config.gateways.values()):
            err_console.print(
                f"[red]error[/red]: no IB Gateway lists portfolio {portfolio!r} "
                "([brokers.ibkr.gateways.<name>] portfolios)"
            )
            raise typer.Exit(code=1)
        [result] = run_gateway_checks(
            state,
            config,
            which,
            settings=settings.production.live,
            portfolio_ids=[portfolio],
            actions_for=actions_reader(lambda: DuckDBLake(settings.lake.path, read_only=True)),
            settlement=settings.production.risk.rules.account_rules,
        )
    finally:
        state.close()
    report = result.report
    console.print(f"{report.id}: {_styled(report.status)} ({counted(len(report.items), 'item')})")
    if report.items:
        console.print(_items_table("unexplained", report.items))
    if report.detail:
        console.print(f"broker: {report.detail}")
    if report.halt_id:
        console.print(f"broker_drift halt: #{report.halt_id}")
    if report.paused:
        console.print(f"auto paused: {', '.join(report.paused)}")
    if report.status in ("drift", "outage", "fault"):
        raise typer.Exit(code=1)


@app.command("settle-stop")
def settle_stop_cmd(
    client_id: str = typer.Argument(..., help="the stop's client id, as the alert or log names it"),
    price: float | None = typer.Option(None, "--price", help="what it filled at, per share"),
    on: str | None = typer.Option(None, "--on", help="the day it filled, YYYY-MM-DD"),
    not_filled: bool = typer.Option(False, "--not-filled", help="it ended with no fill"),
    reason: str = typer.Option(..., "--reason", help="where you read it, kept in the audit log"),
) -> None:
    """Say what happened to a protective stop the broker no longer reports
    after a long time off. Read it in the broker's own app first. Its
    portfolio sends nothing until this is known (docs/runbooks/reconcile-drift.md)."""
    from datetime import UTC, date, datetime, time, timedelta

    from stonks.cli_common import shell_actor
    from stonks.production.live.lost_stops import SettleError, settle_stop

    if not_filled == (price is not None):
        raise typer.BadParameter("give either --price with --on, or --not-filled")
    filled_at: datetime | None = None
    if price is not None:
        try:
            day = date.fromisoformat(on or "")
        except ValueError:
            raise typer.BadParameter("a day as YYYY-MM-DD", param_hint="--on") from None
        # the end of the day, so it follows an entry of the same day
        now = datetime.now(UTC)
        filled_at = datetime.combine(day, time(23, 0), UTC)
        if day == now.date():
            filled_at = min(filled_at, now - timedelta(seconds=1))
    _, state = _state()
    try:
        done = settle_stop(
            state, client_id, actor=shell_actor(), reason=reason, price=price, filled_at=filled_at
        )
    except SettleError as exc:
        err_console.print(f"[red]error[/red]: {exc}")
        raise typer.Exit(code=1) from None
    finally:
        state.close()
    if done["outcome"] == "filled":
        console.print(f"booked: {done['quantity']:g} {done['ticker']} at {done['price']:g}")
    else:
        console.print(f"{done['ticker']}: marked as ended with no fill")


@app.command("months")
def months_cmd(
    portfolio: str = typer.Option(..., "--portfolio", help="a portfolio id"),
    as_json: bool = typer.Option(False, "--json", help="print JSON"),
) -> None:
    """Each ended month checked against the broker's statement
    (REQ-LEAD-SEAL-7): Checked against the broker, or how many items
    differ. The end-of-day check writes them."""
    from stonks.production.live.broker_month import can_answer, month_label, month_marks

    _, state = _state()
    try:
        marks = month_marks(state, portfolio)
    finally:
        state.close()
    if as_json:
        rows = [
            {
                "month": m.month,
                "status": m.status,
                "label": month_label(m),
                "compared": dict(m.compared),
                "pending": m.pending,
                "statement_to": m.statement_to.isoformat() if m.statement_to else None,
                "differences": [d.to_dict() for d in m.differences],
            }
            for m in marks
        ]
        typer.echo(json.dumps(rows, indent=2, sort_keys=True))
        return
    if not marks:
        console.print(f"no month of {portfolio} has been checked against a statement yet")
        return
    table = Table(title=f"{portfolio}: months against the broker's statement")
    for col in ("month", "result", "fills", "fees", "dividends", "cash flows"):
        table.add_column(col)
    for m in marks:
        style = {"checked": "green", "differs": "red"}.get(m.status, "yellow")
        status_text = month_label(m)
        table.add_row(
            m.month,
            f"[{style}]{status_text}[/{style}]",
            *(str(m.compared.get(k, 0)) for k in ("fills", "fees", "dividends", "cash_flows")),
        )
    console.print(table)
    for m in marks:
        open_items = sum(1 for d in m.differences if can_answer(d))
        if (n := m.unclaimed_flows - open_items) > 0:
            what = "1 deposit or withdrawal" if n == 1 else f"{n} deposits or withdrawals"
            console.print(f"{m.month}: {what} on the statement, not this portfolio's by its owner.")
        if m.differences:
            console.print(f"{m.month}:")
            for d in m.differences:
                console.print(f"  {d.kind} {d.key}: {d.detail}", markup=False)
            if any(can_answer(d) for d in m.differences):
                console.print(
                    "  If a deposit or withdrawal is the portfolio's, record it with `stonks"
                    " cash-flows record`. If it is not, say so with `stonks reconcile not-mine`."
                )


@app.command("not-mine")
def not_mine_cmd(
    month: str = typer.Argument(..., help="the month, YYYY-MM"),
    key: str = typer.Argument(..., help="the item, as `stonks reconcile months` prints it"),
    portfolio: str = typer.Option(..., "--portfolio", help="a portfolio id"),
) -> None:
    """Say that a deposit or withdrawal on the broker's statement is not this
    portfolio's money (REQ-LEAD-SEAL-7). The answer is kept for good."""
    from stonks.production.live.broker_month import answer_flow, month_label

    _, state = _state()
    try:
        done = answer_flow(state, portfolio, month, key, actor=cli_common.shell_actor_name())
    except ValueError as exc:
        err_console.print(str(exc), markup=False)
        raise typer.Exit(1) from exc
    finally:
        state.close()
    console.print(f"{done.month}: {month_label(done)}")
