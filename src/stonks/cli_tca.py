"""``stonks tca``: transaction cost analysis and the trade journal (BL-32).

Mounted by :mod:`stonks.cli`. Every command runs as the operator
(``service:cli``, every book) unless ``--user`` names a user, who then only
sees their own portfolios."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from stonks import cli_common

# ``_call`` and ``_day`` keep their names: cli_journal and cli_tax import them from here
from stonks.cli_common import call as _call
from stonks.cli_common import parse_day as _day
from stonks.core.progress import counted
from stonks.production.tca import GROUP_BYS

app = typer.Typer(
    help="Transaction cost analysis and the trade journal (BL-32)", no_args_is_help=True
)


class _LazyConsole:
    """A fresh rich console per call, so the terminal width is read when a
    command prints, not at import."""

    def print(self, *args: Any, **kwargs: Any) -> None:
        Console().print(*args, **kwargs)


console = _LazyConsole()

_USER = typer.Option(
    None, "--user", help="act as this user (email or id); default: the operator (service:cli)"
)
_PORTFOLIO = typer.Option(
    None, "--portfolio", help="portfolio id; default: the default book (or the user's own)"
)
_SINCE = typer.Option(None, "--since", help="orders decided on or after this day (YYYY-MM-DD)")


def _service() -> tuple[Any, Any]:
    from stonks.app.tca import TcaService

    return cli_common.service(TcaService)


def _who(context: Any, user: str | None) -> Any:
    from stonks.cli import _halt_scope

    return _halt_scope(context, user)


def _portfolio(context: Any, scope: Any, portfolio: str | None) -> str:
    """The portfolio a read is about: ``portfolio`` if the caller may read
    it, else the default book (operator) or the user's oldest open one."""
    from stonks.accounts import DEFAULT_PORTFOLIO_ID, NotFound, owned_portfolio

    with context.state() as state:
        if portfolio is not None:
            try:
                return owned_portfolio(state, scope, portfolio).id
            except NotFound:
                raise typer.BadParameter(
                    f"no portfolio {portfolio!r}", param_hint="--portfolio"
                ) from None
        if scope.is_service:
            return DEFAULT_PORTFOLIO_ID
        rows = state.sql(
            "SELECT id FROM portfolios WHERE owner_id = ? AND status != 'archived'"
            " ORDER BY id != ?, created_at, id LIMIT 1",
            [scope.user_id, DEFAULT_PORTFOLIO_ID],
        )
    if not rows:
        raise typer.BadParameter("this user has no portfolio yet", param_hint="--user")
    return rows[0]["id"]


def _bps(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}"


@app.command("summary")
def summary(
    by: str = typer.Option(
        "all",
        "--by",
        help="all | strategy | ticker | portfolio | algo | order_type | day | week | month",
    ),
    since: str | None = _SINCE,
    until: str | None = typer.Option(None, "--until", help="orders decided on or before this day"),
    strategy: str | None = typer.Option(None, "--strategy", help="one strategy id"),
    ticker: str | None = typer.Option(None, "--ticker", help="one ticker"),
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
) -> None:
    """Implementation shortfall in bps: delay, impact, fees and opportunity
    cost, next to the cost model's estimate."""
    if by not in GROUP_BYS:
        raise typer.BadParameter(f"one of {', '.join(GROUP_BYS)}", param_hint="--by")
    context, service = _service()
    scope = _who(context, user)
    pf = _portfolio(context, scope, portfolio)
    view = _call(
        lambda: service.summary(
            pf,
            by=by,  # type: ignore[arg-type]
            since=_day(since, "--since"),
            until=_day(until, "--until"),
            strategy_id=strategy,
            ticker=ticker,
        )
    )
    left_out = view.orders_without_decision
    note = (
        f"{left_out} order{'' if left_out == 1 else 's'} with no decision price left out"
        if left_out
        else None
    )
    if not view.groups:
        console.print("no orders with a recorded decision")
        if note:
            console.print(note)
        return
    table = Table(title=f"implementation shortfall, bps ({pf}, by {by})")
    for col in (
        by,
        "orders",
        "filled",
        "notional",
        "delay",
        "impact",
        "fees",
        "IS",
        "opportunity",
        "convention",
        "model",
        "gap",
    ):
        table.add_column(col)
    for g in view.groups:
        table.add_row(
            g.key,
            str(g.orders),
            str(g.filled_orders),
            f"{g.filled_notional:,.0f}",
            _bps(g.delay_bps),
            _bps(g.impact_bps),
            _bps(g.fee_bps),
            _bps(g.is_bps),
            _bps(g.opportunity_bps),
            _bps(g.convention_bps),
            _bps(g.expected_bps),
            _bps(g.model_gap_bps),
        )
    console.print(table)
    if note:
        console.print(note)


@app.command("journal")
def journal(
    since: str | None = _SINCE,
    strategy: str | None = typer.Option(None, "--strategy", help="one strategy id"),
    ticker: str | None = typer.Option(None, "--ticker", help="one ticker"),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="orders to show"),
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
) -> None:
    """The trade journal, newest first: reason, signal, outcome and notes."""
    context, service = _service()
    scope = _who(context, user)
    pf = _portfolio(context, scope, portfolio)
    page = _call(
        lambda: service.journal(
            pf, since=_day(since, "--since"), strategy_id=strategy, ticker=ticker, limit=limit
        )
    )
    if not page.items:
        console.print("no orders")
        return
    table = Table(title=f"trade journal ({pf}, {len(page.items)} of {page.total})")
    for col in ("order", "strategy", "side", "status", "trigger", "score", "IS bps", "notes"):
        table.add_column(col)
    for e in page.items:
        score = (e.context or {}).get("score")
        table.add_row(
            e.client_id,
            e.strategy_id or "-",
            e.side,
            e.status,
            e.trigger or "-",
            "-" if score is None else f"{score:.4g}",
            _bps(e.shortfall.is_bps if e.shortfall else None),
            " | ".join(n.note for n in e.notes) or "-",
        )
    console.print(table)


@app.command("order")
def order(
    client_id: str = typer.Argument(..., help="the order's client id"),
    user: str | None = _USER,
) -> None:
    """One order in full: decision, context, shortfall and notes."""
    context, service = _service()
    entry = _call(lambda: service.order(_who(context, user), client_id))
    console.print(f"[bold]{entry.client_id}[/bold] {entry.side} {entry.quantity:g} {entry.ticker}")
    console.print(
        f"  status: {entry.status}" + (f" ({entry.status_reason})" if entry.status_reason else "")
    )
    console.print(f"  strategy: {entry.strategy_id or '-'}, trigger: {entry.trigger or '-'}")
    console.print(f"  decided: {entry.decided_at or '-'} at {entry.decision_price or '-'}")
    for key, value in (entry.context or {}).items():
        console.print(f"  context.{key}: {value}", markup=False)
    if entry.shortfall is not None:
        for key, value in entry.shortfall.model_dump().items():
            shown = "-" if value is None else f"{value:.4g}" if isinstance(value, float) else value
            console.print(f"  {key}: {shown}", markup=False)
    elif entry.shortfall_missing == "no_decision_price":
        console.print("  shortfall: none, no decision price was recorded")
    for n in entry.notes:
        console.print(f"  note #{n.id} by {n.author} ({n.updated_at}): {n.note}", markup=False)


@app.command("note")
def note(
    client_id: str = typer.Argument(..., help="the order's client id"),
    text: str = typer.Argument(..., help="the note"),
    user: str | None = _USER,
) -> None:
    """Add a note to an order."""
    from stonks.app.tca import NoteRequest

    context, service = _service()
    view = _call(lambda: service.add_note(_who(context, user), client_id, NoteRequest(note=text)))
    console.print(f"[green]note #{view.id} added[/green] to {client_id}")


@app.command("edit-note")
def edit_note(
    note_id: int = typer.Argument(..., help="the note id"),
    text: str = typer.Argument(..., help="the new text"),
    user: str | None = _USER,
) -> None:
    """Replace the text of a note you wrote."""
    from stonks.app.tca import NoteRequest

    context, service = _service()
    view = _call(lambda: service.update_note(_who(context, user), note_id, NoteRequest(note=text)))
    console.print(f"[green]note #{view.id} updated[/green]")


@app.command("note-history")
def note_history(
    note_id: int = typer.Argument(..., help="the note id"), user: str | None = _USER
) -> None:
    """Every saved text of a note, newest first."""
    context, service = _service()
    for v in _call(lambda: service.note_history(_who(context, user), note_id)):
        console.print(f"version {v.version} by {v.saved_by} ({v.saved_at}): {v.note}", markup=False)


@app.command("quality")
def quality(
    month: str | None = typer.Option(
        None, "--month", help="the month, like 2026-03; default: the last finished one"
    ),
    as_json: bool = typer.Option(False, "--json", help="print JSON"),
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
) -> None:
    """One month's orders by order type: fill rate, price improvement and
    cost against the cost model."""
    context, service = _service()
    scope = _who(context, user)
    pf = _portfolio(context, scope, portfolio)
    last_month = datetime.now(UTC).date().replace(day=1) - timedelta(days=1)
    view = _call(lambda: service.quality(pf, month or f"{last_month:%Y-%m}"))
    if as_json:
        typer.echo(view.model_dump_json())
        return
    money = "real money" if view.series == "live" else "paper"
    if not view.groups:
        console.print(f"no {money} orders to measure in {view.month}")
    else:
        table = Table(title=f"execution quality, {view.month} ({pf}, {money})")
        for col in ("order type", "orders", "filled", "part", "none", "fill rate",
                    "improvement", "better", "worse", "IS", "model", "gap"):  # fmt: skip
            table.add_column(col)
        for g in view.groups:
            table.add_row(
                g.key,
                str(g.orders),
                str(g.filled),
                str(g.part_filled),
                str(g.unfilled),
                "-" if g.fill_rate is None else f"{g.fill_rate:.0%}",
                _bps(g.improvement_bps),
                str(g.improved),
                str(g.worse),
                _bps(g.is_bps),
                _bps(g.expected_bps),
                _bps(g.model_gap_bps),
            )
        console.print(table)
    from stonks.core.progress import counted

    if view.other_series_orders:
        console.print(f"{counted(view.other_series_orders, 'order')} on the other side of the move"
                      " to or from real money left out")  # fmt: skip
    if view.orders_without_decision:
        n = counted(view.orders_without_decision, "order")
        console.print(f"{n} with no decision price left out")
    if view.fx_missing:
        console.print(
            f"{counted(view.fx_missing_orders, 'order')} left out, no exchange rate for"
            f" {', '.join(view.fx_missing)}"
        )


@app.command("refresh")
def refresh() -> None:
    """Fill the next session's open and close of past orders from the lake
    (every trading run does this at its end)."""
    from stonks.production.tca import refresh_benchmarks

    context, _ = _service()
    with context.lake() as lake, context.state() as state:
        updated = refresh_benchmarks(state, lake)
    console.print(f"benchmark prices filled for {counted(updated, 'order')}")


# ---- intraday (roadmap 21.3.5) ------------------------------------------------------


def _start_of(day: date | None) -> datetime | None:
    return datetime.combine(day, time.min, UTC) if day is not None else None


def _end_of(day: date | None) -> datetime | None:
    return datetime.combine(day, time.max, UTC) if day is not None else None


def _intraday_interval(code: str) -> Any:
    from stonks.core.interval import Interval

    try:
        interval = Interval.parse(code)
    except ValueError:
        raise typer.BadParameter(f"unknown interval {code!r}", param_hint="--interval") from None
    if not interval.is_intraday:
        raise typer.BadParameter("an intraday interval, like 1m", param_hint="--interval")
    return interval


_RECORDING = typer.Option(
    None, "--recording", help="recorded stream folder; default: \\[streaming.record] dir"
)
_INTERVAL = typer.Option("1m", "--interval", help="the book's bar interval (intraday)")


@app.command("intraday")
def intraday(
    by: str = typer.Option(
        "all", "--by", help="order | all | strategy | sleeve | ticker | portfolio | day"
    ),
    since: str | None = _SINCE,
    until: str | None = typer.Option(None, "--until", help="orders decided on or before this day"),
    strategy: str | None = typer.Option(None, "--strategy", help="one strategy id"),
    ticker: str | None = typer.Option(None, "--ticker", help="one ticker"),
    interval: str = _INTERVAL,
    recording: str | None = _RECORDING,
    as_json: bool = typer.Option(False, "--json", help="print JSON"),
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
) -> None:
    """Intraday shortfall: arrival at the next minute, spread from the
    recorded quotes, per order or per group (a sleeve is a portfolio and
    strategy)."""
    from stonks.production.intraday_tca import (
        INTRADAY_GROUP_BYS,
        MinuteBars,
        QuoteBook,
        lake_bar_reader,
        load_intraday_tca,
        summarize_intraday,
    )

    if by != "order" and by not in INTRADAY_GROUP_BYS:
        raise typer.BadParameter(
            f"order or one of {', '.join(INTRADAY_GROUP_BYS)}", param_hint="--by"
        )
    step = _intraday_interval(interval)
    lo, hi = _start_of(_day(since, "--since")), _end_of(_day(until, "--until"))
    context, _ = _service()
    scope = _who(context, user)
    pf = _portfolio(context, scope, portfolio)
    root = recording or context.settings.streaming.record.dir
    quotes = QuoteBook.from_recording(root, end=hi)
    with context.lake() as lake, context.state() as state:
        bars = MinuteBars(lake_bar_reader(lake, step), interval=step, end=hi)
        rows = load_intraday_tca(
            state, quotes, bars, pf, since=lo, until=hi, strategy_id=strategy, ticker=ticker
        )
    if by == "order":
        if as_json:
            typer.echo(json.dumps([r.as_dict() for r in rows], default=str))
        elif not rows:
            console.print("no intraday orders")
        else:
            console.print(_order_table(pf, rows))
        return
    groups = summarize_intraday(rows, by)  # type: ignore[arg-type]
    if as_json:
        typer.echo(json.dumps([g.as_dict() for g in groups], default=str))
    elif not groups:
        console.print("no intraday orders")
    else:
        console.print(_group_table(pf, by, groups))


def _order_table(pf: str, rows: Any) -> Table:
    table = Table(title=f"intraday shortfall, bps ({pf}, {len(rows)} orders)")
    for col in ("order", "strategy", "side", "arrival", "delay", "spread", "residual",
                "fees", "IS", "quoted"):  # fmt: skip
        table.add_column(col)
    for r in rows:
        s = r.order.shortfall
        table.add_row(
            r.order.client_id,
            r.order.strategy_id or "-",
            r.order.side,
            r.arrival_source or "-",
            _bps(s.delay_bps),
            _bps(r.spread_cost_bps),
            _bps(r.residual_impact_bps),
            _bps(s.fee_bps),
            _bps(s.is_bps),
            _bps(r.decision_spread_bps),
        )
    return table


def _group_table(pf: str, by: str, groups: Any) -> Table:
    table = Table(title=f"intraday shortfall, bps ({pf}, by {by})")
    for col in (by, "orders", "filled", "notional", "delay", "impact", "spread", "residual",
                "fees", "IS", "opportunity", "quoted", "model", "gap"):  # fmt: skip
        table.add_column(col)
    for g in groups:
        b = g.base
        table.add_row(
            g.key,
            str(b.orders),
            str(b.filled_orders),
            f"{b.filled_notional:,.0f}",
            _bps(b.delay_bps),
            _bps(b.impact_bps),
            _bps(g.spread_cost_bps),
            _bps(g.residual_impact_bps),
            _bps(b.fee_bps),
            _bps(b.is_bps),
            _bps(b.opportunity_bps),
            _bps(g.decision_spread_bps),
            _bps(b.expected_bps),
            _bps(b.model_gap_bps),
        )
    return table


@app.command("calibrate")
def calibrate(
    end: str = typer.Option(..., "--end", help="last day of evidence (YYYY-MM-DD); nothing later"),
    start: str | None = typer.Option(None, "--start", help="first day of evidence"),
    interval: str = _INTERVAL,
    recording: str | None = _RECORDING,
    portfolio: str | None = typer.Option(None, "--portfolio", help="one portfolio; default: all"),
    out: str | None = typer.Option(None, "--out", help="write the proposed block to this file"),
    as_json: bool = typer.Option(False, "--json", help="print the fit as JSON"),
) -> None:
    """Fit the cost model's spread and impact to recorded quotes and intraday
    fills, and propose a \\[backtest.costs] block. Never applied: review it and
    copy it into your config by hand."""
    from stonks.production.intraday_tca import calibrate_minute_costs, lake_bar_reader

    step = _intraday_interval(interval)
    last = _day(end, "--end")
    if last is None:  # pragma: no cover - typer requires --end
        raise typer.BadParameter("required", param_hint="--end")
    context, _ = _service()
    root = recording or context.settings.streaming.record.dir
    with context.lake() as lake, context.state() as state:
        fit = calibrate_minute_costs(
            state,
            root,
            lake_bar_reader(lake, step),
            start=_day(start, "--start"),
            end=last,
            current=context.settings.backtest.costs,
            interval=step,
            asset_classes=_asset_classes(lake),
            portfolio_id=portfolio,
        )
    block = fit.to_toml()
    if out is not None:
        Path(out).write_text(block, encoding="utf-8")
    if as_json:
        typer.echo(json.dumps({**fit.as_dict(), "proposed_toml": block}, default=str))
        return
    console.print(
        f"quotes: {sum(fit.quotes.values())}, fills used: {fit.fills_used} of {fit.fills}",
        markup=False,
    )
    for cls, value in sorted(fit.half_spreads.items()):
        console.print(f"  {cls} half spread: {value:.2f} bps", markup=False)
    if fit.impact_bps is not None:
        console.print(
            f"  impact: {fit.impact_bps:.1f} bps at a whole bar (r2 {fit.impact_r2:.2f},"
            f" residual sd {fit.residual_std_bps:.1f} bps)",
            markup=False,
        )
    for text in fit.notes:
        console.print(f"  note: {text}", markup=False)
    if out is not None:
        console.print(f"proposal written to {out} (not applied)", markup=False)
    else:
        typer.echo(block)


def _asset_classes(lake: Any) -> dict[str, Any]:
    """Each instrument's asset class; a ticker the lake does not know reads
    as equity."""
    frame = lake.sql("SELECT id, asset_class FROM instruments")
    return {str(r.id): str(r.asset_class) for r in frame.itertuples(index=False) if r.asset_class}
