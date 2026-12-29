"""``stonks live``: going live from the shell.

- ``live stage show|report|promote|demote`` and ``live preview``: the live
  stages, their gates and the dry-run preview (roadmap 19.9). A promotion
  needs a passing gate report computed now and asks you to type the target
  stage. A demotion needs a reason only. A preview never sends an order.
- ``live route-report`` is the quarterly report per live route
  (``production.live.route_report``, REQ-LEAD-BRK-13).
- ``live soak-report`` sums up N trading days of a broker portfolio's paper
  trading (``production.soak``). It only reads the state DB.
- ``live reconcile`` syncs a portfolio's open orders with its broker now.
- ``halts drill`` runs the kill switch drill (``production.drills``) on a
  scratch state DB with the simulated working-order broker. It never
  touches production data and never sends a real order (roadmap 19.11).

Mounted by :mod:`stonks.cli`. The shell runs as the operator
(``service:cli``, any portfolio) and logs changes under ``cli:<os user>``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import typer
from rich.table import Table

from stonks import cli_common
from stonks.cli_common import JSON_FLAG, console, err_console, print_json
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import counted

app = typer.Typer(
    help="Going live: stages, gates, the dry-run preview, the paper soak report and reconcile",
    no_args_is_help=True,
)
stage_app = typer.Typer(help="A portfolio's live stage and its gate", no_args_is_help=True)
app.add_typer(stage_app, name="stage")


#: Brokers the drill may use. Only the simulated one: the drill never sends
#: a real order (the IBKR paper round trip is the live contract tests' job).
DRILL_BROKERS = ("simulated",)


def _settings() -> Any:
    from stonks.cli import _settings as load

    return load()


def _parse_day(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise typer.BadParameter(f"not a date: {value!r} (use YYYY-MM-DD)") from None


@app.command("soak-report")
def soak_report_cmd(
    portfolio: str = typer.Option(..., "--portfolio", help="the broker portfolio id"),
    days: int = typer.Option(20, "--days", min=1, help="trading days to look back"),
    end: str | None = typer.Option(None, "--end", help="last day (YYYY-MM-DD), default today"),
    model: str | None = typer.Option(
        None, "--model", help="test book portfolio id (default: the paper twin)"
    ),
    as_json: bool = JSON_FLAG,
    strict: bool = typer.Option(False, "--strict", help="exit 1 when the soak is not clean"),
) -> None:
    """Sum up N trading days of paper trading at the broker: outcomes,
    slippage, fills against the test book, gateway outages and drift."""
    from stonks.app.drills import live_soak_report

    report = live_soak_report(
        _settings(),
        portfolio_id=portfolio,
        days=days,
        end=_parse_day(end),
        model_portfolio_id=model,
    )
    if as_json:
        print_json(report.to_dict())
    else:
        _print_soak(report)
    if strict and not report.clean:
        raise typer.Exit(code=1)


@app.command("route-report")
def route_report_cmd(
    quarter: str | None = typer.Option(
        None, "--quarter", help="the quarter, like 2026-Q4 (default: this quarter)"
    ),
    as_json: bool = typer.Option(False, "--json", help="print JSON"),
) -> None:
    """The quarterly report per real-money route: orders sent, orders sent twice,
    unexplained differences and the share of positions with a resting stop
    or a written acceptance. Counts only, no personal data."""
    from stonks.app.context import AppContext
    from stonks.production.controls_review import quarter_of
    from stonks.production.live.route_report import route_report

    settings = _settings()
    q = quarter or quarter_of(SYSTEM_CLOCK.now().date())
    try:
        with AppContext(settings).state() as state:
            report = route_report(state, settings, q)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--quarter") from exc
    if as_json:
        typer.echo(json.dumps(report.to_dict(), indent=2, default=str))
        return
    table = Table(title=f"Real-money routes, {report.quarter}")
    for col in ("route", "books", "sent", "sent twice", "unexplained", "protected"):
        table.add_column(col)
    for r in report.routes:
        share = "no positions" if r.protected_share is None else f"{r.protected_share:.0%}"
        table.add_row(
            r.route,
            str(r.portfolios),
            str(r.orders_sent),
            str(r.sent_twice),
            str(r.unexplained),
            f"{share} ({r.protected} of {r.positions})",
        )
    console.print(table)
    if not report.routes:
        console.print("no portfolio traded real money in this quarter")


@app.command("reconcile")
def reconcile_cmd(
    portfolio: str = typer.Option("pf_default", "--portfolio", help="the portfolio id"),
) -> None:
    """Sync a portfolio's open orders and fills with its broker now, as the
    submit job does before it sends. Reads the broker, never sends."""
    from rich.markup import escape

    from stonks.app.drills import reconcile_portfolio

    settings = _settings()
    try:
        out = reconcile_portfolio(settings, portfolio_id=portfolio)
    except Exception as exc:
        err_console.print(f"[red]{portfolio} was not reconciled[/red]: {escape(str(exc))}")
        raise typer.Exit(code=1) from None
    if out is None:
        console.print(f"{portfolio} trades at no external broker: nothing to reconcile")
        return
    s = out.summary
    console.print(
        f"checked {s.orders_checked} orders, updated {s.orders_updated}, "
        f"booked {s.fills_inserted} fills"
    )
    for label, ids in (
        ("still unknown", out.unresolved),
        ("failed", s.failed_orders),
        ("fills with no order", s.orphan_fills),
    ):
        if ids:
            console.print(f"[yellow]{label}[/yellow]: {', '.join(ids)}")
    if not out.ok:
        raise typer.Exit(code=1)


@app.command("journal")
def journal_cmd(
    paths: list[Path] = typer.Argument(  # noqa: B008
        ..., help="journal files (.jsonl) or folders"
    ),
    kind: list[str] = typer.Option(  # noqa: B008
        [], "--kind", help="only these kinds: call, order_status, execution, error"
    ),
    as_json: bool = typer.Option(False, "--json", help="print the events as JSON lines"),
) -> None:
    """Read the broker event journal (\\[brokers.ibkr.journal]):
    each gateway call in order, with order status, executions and errors.
    Replay a journal in a test with ``ReplayIbClient.from_files``."""
    from stonks.execution.brokers.ibkr.journal import journal_summary, read_journal

    files: list[Path] = []
    for path in paths:
        files.extend(sorted(path.rglob("*.jsonl")) if path.is_dir() else [path])
    missing = [str(f) for f in files if not f.is_file()]
    if missing or not files:
        raise typer.BadParameter(f"no journal file at {', '.join(missing) or 'those paths'}")
    events = read_journal(files)
    if kind:
        events = [e for e in events if e.kind in set(kind)]
    if as_json:
        for e in events:
            typer.echo(json.dumps(e.as_dict(), default=str))
        return
    table = Table("seq", "at", "kind", "call", "detail")
    for row in journal_summary(events):
        table.add_row(str(row["seq"]), row["at"], row["kind"], row["method"], row["detail"])
    console.print(table)
    errors = sum(1 for e in events if e.kind == "error")
    console.print(f"{len(events)} events, {errors} errors")


def _bps(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f} bps"


def _print_soak(report: Any) -> None:
    table = Table(title=f"paper soak {report.portfolio_id} ({report.start} to {report.end})")
    table.add_column("item")
    table.add_column("value")
    rows: list[tuple[str, str]] = [
        ("trading days", f"{report.days_observed} of {report.days_requested}"),
        ("orders", str(report.orders)),
        ("filled / partial", f"{report.filled} / {report.partially_filled}"),
        ("rejected", f"{report.rejected} ({report.reject_rate:.1%})"),
        ("cancelled", str(report.cancelled)),
        ("unknown outcome", str(report.unknown)),
        ("slippage mean / worst", f"{_bps(report.slippage.mean_bps)} / "
                                  f"{_bps(report.slippage.worst_bps)}"),
        ("gateway outages / recovered", f"{report.outages} / {report.reconnects}"),
        ("broker drift halts", str(report.drift_halts)),
    ]  # fmt: skip
    vs = report.vs_model
    if vs is None:
        rows.append(("test book", "none"))
    else:
        rows.append(
            (
                f"vs model {vs.model_portfolio_id}",
                f"{vs.matched} matched, {vs.model_only} missing, {vs.broker_only} extra, "
                f"price gap {_bps(vs.price_gap_bps)}",
            )
        )
    drift = report.drift
    rows.append(
        (
            "reconcile reports",
            "no table" if drift is None else f"{drift.reports}, {drift.with_drift} with drift",
        )
    )
    for reason, count in report.reject_reasons.items():
        rows.append((f"  rejected: {reason}", str(count)))
    for item, value in rows:
        table.add_row(item, value)
    console.print(table)
    if report.clean:
        console.print("[green]clean[/green]")
        return
    console.print("[yellow]not clean[/yellow]")
    for finding in report.findings:
        console.print(f"  - {finding}")


def register(halts_app: typer.Typer) -> None:
    """Add ``drill`` to the ``halts`` group."""

    @halts_app.command("drill")
    def halts_drill(
        broker: str = typer.Option(
            "simulated", "--broker", help=f"one of {list(DRILL_BROKERS)} (never a real broker)"
        ),
        ticker: str = typer.Option("AAPL.US", "--ticker", help="the drill order's ticker"),
        price: float = typer.Option(
            100.0, "--price", min=0.01, help="reference price; the limit sits at half of it"
        ),
        timeout: float = typer.Option(
            10.0, "--timeout", min=0.1, help="seconds the cancel may take"
        ),
        json_out: str | None = typer.Option(
            None, "--json-out", help="also write the report as JSON to this file"
        ),
        portfolio: str | None = typer.Option(
            None,
            "--portfolio",
            help="record the drill for this portfolio only (default: for every portfolio)",
        ),
        record: bool = typer.Option(
            True, "--record/--no-record", help="record the run for the live stage gates"
        ),
        routes: int = typer.Option(
            1,
            "--routes",
            min=1,
            max=20,
            help="drill this many simulated routes at once (3 or more), each timed",
        ),
        silent_route: bool = typer.Option(
            False,
            "--silent-route",
            help="with --routes: one route never answers, to prove the time limit",
        ),
    ) -> None:
        """Stop trading drill, dry run: on a scratch state, place a tiny limit
        far from the market, stop trading for everyone, and check that new
        orders stop and the working order is cancelled at the broker. The run
        is then recorded in the real state DB, where the live_small and
        live_scale stage gates look for a recent passing drill."""
        from stonks.app.drills import run_kill_switch_drill_scratch
        from stonks.cli import _cli_actor

        if broker not in DRILL_BROKERS:
            raise typer.BadParameter(
                f"--broker must be one of {list(DRILL_BROKERS)}", param_hint="--broker"
            )
        if routes > 1 or silent_route:
            _route_drill(routes, silent_route, ticker, price, record, json_out)
            return
        try:
            report = run_kill_switch_drill_scratch(
                _settings(),
                ticker=ticker,
                reference_price=price,
                cancel_timeout=timeout,
                record=record,
                ran_by=_cli_actor(),
                portfolio_id=portfolio,
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="--portfolio") from exc
        if json_out:
            Path(json_out).write_text(json.dumps(report.to_dict(), indent=2, default=str))
        table = Table(title=f"Stop trading drill ({report.broker} broker, scratch state)")
        for col in ("step", "result", "detail", "ms"):
            table.add_column(col)
        for s in report.steps:
            mark = "[green]ok[/green]" if s.ok else "[red]failed[/red]"
            table.add_row(s.name, mark, s.detail, f"{s.elapsed_ms:g}")
        console.print(table)
        console.print("[green]drill passed[/green]" if report.passed else "[red]drill failed[/red]")
        if report.cancel_sent_seconds is not None:
            console.print(f"cancels sent {report.cancel_sent_seconds:g}s after the request to stop")
        if record:
            scope = f"for {portfolio}" if portfolio else "for every portfolio"
            console.print(f"recorded {scope} (the live stage gates read it)")
            _print_cancel_figure(portfolio)
        if not report.passed:
            raise typer.Exit(code=1)


def _print_cancel_figure(portfolio: str | None) -> None:
    """The 95th percentile of the recorded send times against 1 s
    (REQ-EXEC-BRK-17). Over it warns and never fails the drill (EXEC11)."""
    from stonks.app.drills import cancel_send_figure

    figure = cancel_send_figure(_settings(), portfolio_id=portfolio)
    if figure is None:
        return
    line = (
        f"95th percentile of cancel send times over {counted(figure.drills, 'drill')}:"
        f" {figure.seconds:.3f}s (target {figure.target:g}s)"
    )
    console.print(
        line if figure.within_target else f"[yellow]{line}: slower than the target[/yellow]"
    )


def _route_drill(
    count: int, silent: bool, ticker: str, price: float, record: bool, json_out: str | None
) -> None:
    """``halts drill --routes N``: the drill over several simulated routes
    (REQ-LEAD-BRK-8), each route's cancel timed."""
    from stonks.app.drills import MIN_ROUTES, run_route_drill_scratch
    from stonks.cli import _cli_actor
    from stonks.production.drills import SilentWorkingBroker, SimulatedWorkingBroker

    if count < MIN_ROUTES:
        raise typer.BadParameter(f"--routes needs at least {MIN_ROUTES}", param_hint="--routes")
    brokers: dict[str, object] = {
        f"route_{i + 1}": SimulatedWorkingBroker() for i in range(count - int(silent))
    }
    if silent:
        brokers[f"route_{count}"] = SilentWorkingBroker()
    report = run_route_drill_scratch(
        _settings(),
        routes=brokers,
        silent={f"route_{count}"} if silent else (),
        ticker=ticker,
        reference_price=price,
        record=record,
        ran_by=_cli_actor(),
    )
    if json_out:
        Path(json_out).write_text(json.dumps(report.to_dict(), indent=2, default=str))
    table = Table(title=f"Stop trading drill over {count} routes (limit {report.limit_seconds:g}s)")
    for col in ("route", "result", "seconds", "detail"):
        table.add_column(col)
    for line in report.routes:
        mark = "[green]ok[/green]" if line.ok else "[red]failed[/red]"
        secs = "" if line.seconds is None else f"{line.seconds:g}"
        table.add_row(line.route, mark, secs, line.detail)
    console.print(table)
    console.print(f"engage took {report.engage_seconds:g}s for every route together")
    console.print("[green]drill passed[/green]" if report.passed else "[red]drill failed[/red]")
    if record:
        console.print("recorded. The live stage gates still need a passed `stonks halts drill`")
    if not report.passed:
        raise typer.Exit(code=1)


_REASON = typer.Option(..., "--reason", help="why (logged with the change)")
_TO = typer.Option(
    ...,
    "--to",
    help="sim_paper, gateway_readonly, broker_paper (or exchange_practice), live_small, live_scale",
)


def _service() -> Any:
    from stonks.app.live import LiveService

    return cli_common.service(LiveService)[1]


def _operator() -> Any:
    from stonks.auth import Principal

    return Principal.service("cli")


def _actor() -> str:
    from stonks.cli import _cli_actor

    return _cli_actor()


def _call[T](fn: Callable[[], T]) -> T:
    """Service errors become a red line and exit code 1."""
    from stonks.app.errors import AppError

    try:
        return fn()
    except AppError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from None


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:+.2%}"


def _num(value: float | None, fmt: str = ".1f") -> str:
    return "-" if value is None else format(value, fmt)


def _print_stage(view: Any) -> None:
    money = "real money" if view.real_money else "no real money"
    nxt = view.next_stage or "none (top stage)"
    console.print(f"[bold]{view.portfolio_id}[/bold]: {view.stage} ({money}), next: {nxt}")
    if view.days:
        table = Table(title="gate days")
        for col in ("session", "stage", "sent", "filled", "rejected", "refused", "stuck",
                    "no fee", "TCA gap bps", "book", "model", "drift", "clean"):  # fmt: skip
            table.add_column(col)
        for d in view.days:
            table.add_row(
                d.session_date.isoformat(),
                d.stage,
                str(d.orders_sent),
                str(d.orders_filled),
                str(d.orders_rejected),
                str(d.orders_refused),
                str(d.stuck_orders),
                str(d.fills_missing_commission),
                _num(d.tca_gap_bps),
                _pct(d.live_return),
                _pct(d.model_return),
                "-" if d.drift_items is None else str(d.drift_items),
                "[green]yes[/green]" if d.clean else "[red]no[/red]",
            )
        console.print(table)
    if view.order_checks is not None:
        done = {c.order_type: c for c in view.order_checks.checks}
        if not view.order_checks.order_types:
            console.print(f"{view.order_checks.broker} has no check-only mode", markup=False)
        for kind in view.order_checks.order_types:
            c = done.get(kind)
            said = "not checked yet" if c is None else c.detail
            console.print(f"check of a {kind} order: {said}", markup=False)
    if view.first_orders_left:
        console.print(
            f"the next {counted(view.first_orders_left, 'real order')} stay at the exchange's"
            " smallest size"
        )
    for w in view.warnings:
        console.print(f"[yellow]warning[/yellow]: {w}")
    for c in view.history[:10]:
        console.print(
            f"  {c.created_at:%Y-%m-%d %H:%M} {c.direction} {c.from_stage} -> {c.to_stage}"
            f" by {c.actor}: {c.reason}"
        )
        if c.preview is not None:
            kept = c.preview.preview
            console.print(
                f"    order preview then: {counted(len(kept.orders), 'order')}"
                if kept is not None
                else f"    no order preview then: {c.preview.reason}"
            )


def _print_report(report: Any) -> None:
    verdict = "[green]passes[/green]" if report.passed else "[red]does not pass[/red]"
    target = report.target or "none"
    console.print(f"gate {report.from_stage} -> {target}: {verdict}")
    for c in report.checks:
        mark = {
            True: "[green]pass[/green]",
            False: "[red]fail[/red]",
            None: "[yellow]unknown[/yellow]",
        }
        console.print(f"  {mark[c.passed]} {c.name}: {c.detail}")
    m = report.metrics
    console.print(
        f"  sessions {m['sessions']}, clean streak {m['clean_streak']}, reject rate"
        f" {m['reject_rate']:.1%}, TCA gap {_num(m['tca_gap_bps'])} bps, tracking error"
        f" {'-' if m['tracking_error'] is None else format(m['tracking_error'], '.2%')}"
    )
    if m.get("submit_windows"):
        console.print(
            f"  uptime: the gateway was up in {m['submit_windows_up']} of"
            f" {m['submit_windows']} submit windows"
        )
    if report.notes:
        console.print("  what this broker's paper account does not model:")
        for note in report.notes:
            console.print(f"    - {note}")


@stage_app.command("show")
def stage_show(
    portfolio: str = typer.Argument(..., help="portfolio id"),
    days: int = typer.Option(20, "--days", min=1, max=260, help="sessions of gate metrics"),
    as_json: bool = JSON_FLAG,
) -> None:
    """The stage, the last sessions' gate metrics and the stage changes."""
    view = _call(lambda: _service().stage(_operator(), portfolio, days))
    if as_json:
        print_json(view)
        return
    _print_stage(view)


@stage_app.command("report")
def stage_report(
    portfolio: str = typer.Argument(..., help="portfolio id"), as_json: bool = JSON_FLAG
) -> None:
    """The gate report for the next stage, computed now."""
    report = _call(lambda: _service().gate_report(_operator(), portfolio))
    if as_json:
        print_json(report)
        if not report.passed:
            raise typer.Exit(code=1)
        return
    _print_report(report)
    if not report.passed:
        raise typer.Exit(code=1)


@stage_app.command("path")
def stage_path(
    portfolio: str = typer.Argument(..., help="portfolio id"), as_json: bool = JSON_FLAG
) -> None:
    """Every gate left between paper and real money, in order, with what clears each."""
    view = _call(lambda: _service().path(_operator(), portfolio))
    if as_json:
        print_json(view)
        return
    marks = {
        "done": "[green]done[/green]",
        "todo": "[red]todo[/red]",
        "waiting": "[yellow]waiting[/yellow]",
        "later": "[dim]later[/dim]",
    }
    console.print(f"[bold]{view.portfolio_id}[/bold]: path to real money from {view.stage}")
    for item in view.items:
        due = f" (earliest {item.due})" if item.due else ""
        console.print(f"  {marks[item.state]} {item.title}{due}: {item.detail}")
        if item.action:
            console.print(f"       next: {item.action}")
    if view.first_real_order:
        console.print(
            f"earliest first real order: {view.first_real_order}"
            f" ({view.first_real_order_sessions} sessions of {view.calendar})"
        )
    for step in view.owner_steps:
        tick = "[green]done[/green]" if step.done else "[dim]not done[/dim]"
        console.print(f"  {tick} {step.title}: {step.detail} ({step.guide})")
    if view.ready:
        console.print("[green]every gate is passed[/green]")


@stage_app.command("check-orders")
def stage_check_orders(
    portfolio: str = typer.Argument(..., help="portfolio id"),
    ticker: str | None = typer.Option(
        None, "--ticker", help="the coin to check with (default: the last one practised)"
    ),
) -> None:
    """Send each order type to the exchange in its check-only mode. Nothing trades."""
    from stonks.app.live import OrderChecksBody

    body = _call(lambda: _body(OrderChecksBody, ticker=ticker))
    view = _call(lambda: _service().check_orders(_operator(), portfolio, body, actor=_actor()))
    _print_stage(view)
    if view.order_checks is None or not all(c.passed for c in view.order_checks.checks):
        raise typer.Exit(code=1)


@app.command("record")
def record(
    portfolio: str = typer.Argument(..., help="portfolio id"), as_json: bool = JSON_FLAG
) -> None:
    """The real-money record, or the paper one before that: the three returns per session, the gap, one
    phrase, whether it is proof yet, the frozen expectation and the events."""
    view = _call(lambda: _service().record(_operator(), portfolio))
    if as_json:
        print_json(view)
        return
    kind = "paper" if view.money == "paper" else "real money"
    console.print(f"{view.portfolio_id} ({kind}): {view.gap_sentence}", markup=False)
    console.print(f"{view.phrase_words}: {view.phrase_reason}", markup=False)
    needed = view.proof.needed if view.proof.needed is not None else "more"
    console.print(
        f"{view.proof.words}: {view.proof.sessions} sessions of {needed} needed", markup=False
    )
    for point in view.points:
        cells = [
            "-" if v is None else f"{v - 1.0:+.2%}" for v in (point.live, point.model, point.replay)
        ]
        console.print(f"  {point.day}  own {cells[0]}  model {cells[1]}  test {cells[2]}")
    for event in view.events:
        console.print(f"  {event.day} {event.title}: {event.reason}", markup=False)


@stage_app.command("promote")
def stage_promote(
    portfolio: str = typer.Argument(..., help="portfolio id"),
    to: str = _TO,
    reason: str = _REASON,
) -> None:
    """One stage up. Needs a passing gate report and asks you to type the stage."""
    from stonks.app.live import StagePromoteBody

    service = _service()
    report = _call(lambda: service.gate_report(_operator(), portfolio))
    _print_report(report)
    if not report.passed:
        raise typer.Exit(code=1)
    typed = cli_common.typed_phrase(
        f"Type {to} to promote {portfolio}", unchanged="the stage did not change"
    )
    body = _call(lambda: _body(StagePromoteBody, to_stage=to, reason=reason, confirm=typed))
    view = _call(lambda: service.promote_from_shell(_operator(), portfolio, body, actor=_actor()))
    console.print(f"[green]promoted[/green]: {portfolio} is now in {view.stage}")


@stage_app.command("demote")
def stage_demote(
    portfolio: str = typer.Argument(..., help="portfolio id"),
    to: str = _TO,
    reason: str = _REASON,
) -> None:
    """Down to a lower stage, with a reason."""
    from stonks.app.live import StageDemoteBody

    body = _call(lambda: _body(StageDemoteBody, to_stage=to, reason=reason))
    view = _call(lambda: _service().demote(_operator(), portfolio, body, actor=_actor()))
    console.print(f"[yellow]demoted[/yellow]: {portfolio} is now in {view.stage}")


@app.command("preview")
def preview(
    portfolio: str = typer.Argument(..., help="portfolio id"), as_json: bool = JSON_FLAG
) -> None:
    """The orders the live book would send now, through every rule and the
    broker's what-if. It never sends an order."""
    view = _call(lambda: _service().preview(_operator(), portfolio))
    if as_json:
        print_json(view)
        return
    console.print(
        f"preview of {view.portfolio_id} on {view.as_of} ({view.stage}): {view.status}"
        + (f", {view.reason}" if view.reason else "")
    )
    if view.account is not None:
        a = view.account
        console.print(
            f"  account: equity {a.equity:,.2f} {a.currency}, cash {a.cash:,.2f},"
            f" settled {a.settled_cash:,.2f}, buying power {a.buying_power:,.2f}"
        )
    if view.orders:
        table = Table(title="orders it would send (not sent)")
        for col in ("side", "ticker", "qty", "type", "limit", "notional", "commission",
                    "margin change", "rules"):  # fmt: skip
            table.add_column(col)
        for o in view.orders:
            w = o.what_if
            table.add_row(
                o.side,
                o.ticker,
                f"{o.quantity:g}",
                o.order_type + (f" {o.time_in_force}" if o.time_in_force else ""),
                _num(o.limit_price, ".2f"),
                _num(o.notional, ",.2f"),
                o.what_if_error or ("-" if w is None else _num(w.commission, ".2f")),
                "-" if w is None else f"{w.initial_margin_change:,.2f}",
                ", ".join(sorted({a.rule for a in o.adjustments})) or "-",
            )
        console.print(table)
    else:
        console.print("  no orders")
    dropped = [a for a in view.adjustments if a.adjusted_quantity <= 0]
    for a in dropped:
        console.print(f"  dropped {a.side} {a.ticker} by {a.rule}: {a.reason}")
    for note in view.notes:
        console.print(f"  [yellow]{note}[/yellow]")
    console.print("[dim]nothing was sent to the broker[/dim]")


def _body(model: Any, **values: Any) -> Any:
    from pydantic import ValidationError as PydanticError

    from stonks.app.errors import ValidationError

    try:
        return model(**values)
    except PydanticError as exc:
        raise ValidationError(str(exc.errors()[0]["msg"])) from None


# ---- rehearsals and time off (REQ-EXEC-STAGE-7, DOWN-6, DOWN-8) -------------------

rehearsal_app = typer.Typer(
    help="Rehearsals before real money: record one after running it", no_args_is_help=True
)
app.add_typer(rehearsal_app, name="rehearsal")


def _readiness() -> Any:
    from stonks.app.live_readiness import LiveReadinessService

    return cli_common.service(LiveReadinessService)[1]


@rehearsal_app.command("record")
def rehearsal_record(
    portfolio: str = typer.Argument(..., help="portfolio id"),
    kind: str = typer.Option(
        ...,
        "--kind",
        help="reauth, gateway_restart, forced_disconnect, broker_outage or downtime",
    ),
    note: str | None = typer.Option(None, "--note", help="what you did, in a line"),
) -> None:
    """After you ran a rehearsal at the broker's paper account, check its
    outcome now (the gateway answers, no drift, and for downtime the stops
    stayed at the broker) and record it for the gate to real money. Reads
    the broker, never sends an order. Exits 1 when it did not pass."""
    from stonks.app.live_readiness import RehearsalBody

    body = _call(lambda: _body(RehearsalBody, kind=kind, note=note))
    rec = _call(lambda: _readiness().record_rehearsal(_operator(), portfolio, body, actor=_actor()))
    table = Table(title=f"Rehearsal {rec.kind} of {portfolio}")
    for col in ("check", "result", "detail"):
        table.add_column(col)
    for c in rec.checks:
        table.add_row(c.name, "[green]ok[/green]" if c.ok else "[red]failed[/red]", c.detail)
    console.print(table)
    console.print("[green]passed[/green]" if rec.passed else "[red]not passed[/red]")
    console.print("recorded (the gate to real money reads it)")
    if not rec.passed:
        raise typer.Exit(code=1)


@rehearsal_app.command("list")
def rehearsal_list(
    portfolio: str = typer.Argument(..., help="portfolio id"), as_json: bool = JSON_FLAG
) -> None:
    """The rehearsals recorded for a portfolio, newest first."""
    view = _call(lambda: _readiness().rehearsals(_operator(), portfolio))
    if as_json:
        print_json(view)
        return
    if not view.items:
        console.print(f"no rehearsal recorded for {portfolio}")
        return
    table = Table(title=f"Rehearsals of {portfolio}")
    for col in ("when", "kind", "result", "by", "failed checks"):
        table.add_column(col)
    for r in view.items:
        failed = ", ".join(c.name for c in r.checks if not c.ok) or "-"
        mark = "[green]passed[/green]" if r.passed else "[red]failed[/red]"
        table.add_row(f"{r.ran_at:%Y-%m-%d %H:%M}", r.kind, mark, r.ran_by, failed)
    console.print(table)


@app.command("downtime")
def downtime_list(
    portfolio: str = typer.Argument(..., help="portfolio id"), as_json: bool = JSON_FLAG
) -> None:
    """Times Stonks was off for a full session while the portfolio traded
    real money, and what changed meanwhile. The owner confirms each one in
    the web app (Portfolios), which lets new buys go out again."""
    view = _call(lambda: _readiness().downtime(_operator(), portfolio))
    if as_json:
        print_json(view)
        return
    if not view.holds:
        console.print(f"{portfolio}: no time off recorded")
        return
    for h in view.holds:
        state = (
            f"confirmed by {h.confirmed_by}" if h.confirmed_at else "[yellow]new buys wait[/yellow]"
        )
        console.print(
            f"#{h.id} off {h.off_from:%Y-%m-%d %H:%M} to {h.off_until:%Y-%m-%d %H:%M} UTC,"
            f" {counted(h.sessions, 'session')} missed: {state}"
        )
        for c in h.changes:
            if c.kind == "fill":
                how = " (stop)" if c.protective else ""
                console.print(f"  {c.side} {c.quantity:g} {c.ticker} at {c.price:g}{how}")
            else:
                console.print(f"  stop on {c.ticker} ended ({c.state})")
