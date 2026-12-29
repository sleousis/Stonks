"""``stonks options``: option chains, the strategy catalog and the options
backtest (roadmap Phase 17), and the strategies that run on paper each
day (REQ-LEAD-OPT-1). Nothing here opens a real position.

Mounted by :mod:`stonks.cli`."""

from __future__ import annotations

import json
from contextlib import nullcontext
from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks.cli_common import (
    JSON_FLAG,
    check_tickers,
    console,
    err_console,
    json_object,
    parse_day,
    print_json,
    require_day,
    split_csv,
)
from stonks.cli_forward import through_app

app = typer.Typer(
    help="Options research: chains, strategies, backtests (Phase 17)", no_args_is_help=True
)


@app.command("ingest")
@through_app(app_writes.options_ingest, audit="ingest.start")
def ingest(
    underlyings: str = typer.Option(
        ..., "--underlyings", callback=check_tickers, help="comma-separated, e.g. AAPL.US"
    ),
    since: str | None = typer.Option(None, "--since", help="first day (YYYY-MM-DD)"),
    until: str | None = typer.Option(None, "--until", help="last day (YYYY-MM-DD)"),
    source_id: str = typer.Option("eodhd", "--source", help="options data source"),
    max_expiry_days: int | None = typer.Option(365, "--max-expiry-days"),
    strike_band: float | None = typer.Option(
        0.3, "--strike-band", help="keep strikes within this share of spot"
    ),
) -> None:
    """Fetch end-of-day option chains into the lake (EODHD needs its
    Marketplace options subscription)."""
    from stonks.cli import _build_source, _open_lake, _settings
    from stonks.options.data.budget import (
        METERED_SOURCES,
        estimate_calls,
        options_budget,
        request_cost,
        store_spent,
    )
    from stonks.options.ingest import ingest_option_quotes
    from stonks.store.state import SqliteState

    first, last = parse_day(since or None, "--since"), parse_day(until or None, "--until")
    settings = _settings()
    source = _build_source(settings, source_id)
    names = split_csv(underlyings)
    metered = source.source_id in METERED_SOURCES
    with SqliteState(settings.state.path) if metered else nullcontext() as state:
        # the backfill's daily allowance meters this run too (REQ-ADV-OPTDATA-15)
        budget = options_budget(settings, source, state) if metered else None
        with _open_lake(settings.lake.path) as lake:
            lake.migrate()
            try:
                result = ingest_option_quotes(
                    source,
                    lake,
                    names,
                    since=first,
                    until=last,
                    max_expiry_days=max_expiry_days,
                    strike_band=strike_band,
                    budget=budget,
                    calls_needed=estimate_calls(
                        len(names),
                        first,
                        last,
                        cost_per_request=request_cost(settings, source.source_id),
                    ),
                )
            finally:
                if budget is not None:
                    store_spent(budget, state)
    if result.refused:
        err_console.print(
            f"[yellow]options ingest #{result.run_id} did not start: "
            f"{next(iter(result.failed.values()), '')}[/yellow]"
        )
        raise typer.Exit(1)
    console.print(
        f"options ingest #{result.run_id}: {result.status}, {result.rows} quotes, "
        f"ok {len(result.ok)}, failed {len(result.failed)}"
    )
    for underlying, error in result.failed.items():
        err_console.print(f"  [red]{underlying}[/red] {error}")
        if underlying in result.resume:
            err_console.print(f"    stored in part, go on with --since {result.resume[underlying]}")


@app.command("chain")
def chain(
    underlying: str = typer.Argument(..., help="e.g. AAPL.US"),
    as_of: str = typer.Option(..., "--as-of", help="YYYY-MM-DD"),
    expiry: str | None = typer.Option(None, "--expiry", help="only this expiry"),
    as_json: bool = JSON_FLAG,
) -> None:
    """One day's chain with our implied vol and Greeks."""
    from stonks.cli import _open_lake, _settings
    from stonks.options.analytics import IV_REASON_TEXT, analyze, shown_iv
    from stonks.options.data.freshness import (
        STALE_AFTER_TRADING_DAYS,
        market_today,
        trading_days_since,
    )
    from stonks.options.market import PricingMarket, pricing_note
    from stonks.options.rates import TreasuryRateCurve
    from stonks.options.store import OptionStore

    day = require_day(as_of, "--as-of")
    want = parse_day(expiry or None, "--expiry")
    settings = _settings()
    with _open_lake(settings.lake.path) as lake:
        snap = OptionStore(lake).chain(underlying, day)
        market = PricingMarket(TreasuryRateCurve.from_lake(lake))
    quotes = [q for q in snap if want is None or q.contract.expiry == want]
    if as_json:
        analyzed = [(q, analyze(q, snap.spot, market=market)) for q in quotes]
        rows = [{"quote": q, "greeks": a.greeks, "iv": shown_iv(a)[0]} for q, a in analyzed]
        print_json({"underlying": underlying, "day": day, "spot": snap.spot, "contracts": rows})
        return
    table = Table(title=f"{underlying} {as_of} (spot {snap.spot})")
    for col in ("contract", "bid", "ask", "iv", "delta", "gamma", "vega/pt", "theta/day"):
        table.add_column(col)
    for q in quotes:
        a = analyze(q, snap.spot, market=market)
        g = a.greeks

        def f(x: Any, fmt: str = ".2f") -> str:
            return "" if x is None else format(x, fmt)

        iv, why = shown_iv(a)

        table.add_row(
            q.contract_id,
            f(q.bid),
            f(q.ask),
            f(iv, ".3f") if why is None else f"- ({IV_REASON_TEXT[why]})",
            f(g.delta if g else None, ".3f"),
            f(g.gamma if g else None, ".4f"),
            f(g.vega_per_point if g else None, ".3f"),
            f(g.theta_per_day if g else None, ".3f"),
        )
    console.print(table)
    old = trading_days_since(day, market_today())
    if snap.quotes and old > STALE_AFTER_TRADING_DAYS:
        console.print(f"[yellow]Stale: quotes from {day}, {old} trading days ago.[/yellow]")
    note = pricing_note(market, day) if snap.quotes else None
    if note is not None:
        console.print(f"[yellow]{note}[/yellow]")


@app.command("iv-history")
def iv_history(
    underlying: str = typer.Argument(..., help="e.g. AAPL.US"),
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD; latest when unset"),
    lookback: int = typer.Option(365, "--lookback", min=20, help="calendar days"),
    as_json: bool = JSON_FLAG,
) -> None:
    """At-the-money implied vol by expiry bucket, with IV rank and IV
    percentile over the lookback (REQ-ADV-OPTDATA-10)."""
    from stonks.cli import _open_lake, _settings
    from stonks.options.data.freshness import market_today
    from stonks.options.data.iv_history import BUCKETS, IvHistoryStore

    day = parse_day(as_of, "--as-of") or market_today()
    settings = _settings()
    with _open_lake(settings.lake.path) as lake:
        store = IvHistoryStore(lake)
        stats = [
            store.stats(underlying, day, bucket_days=b, lookback_days=lookback) for b in BUCKETS
        ]
    found = [s for s in stats if s is not None]
    if not found:
        raise typer.BadParameter(f"no implied vol history for {underlying} on or before {day}")
    if as_json:
        print_json({"underlying": underlying, "lookback_days": lookback, "buckets": found})
        return
    table = Table(title=f"{underlying}: at-the-money implied vol, {lookback} day lookback")
    for col in (
        "days to expiry",
        "as of",
        "vol",
        "IV rank",
        "IV percentile",
        "low",
        "high",
        "days",
    ):
        table.add_column(col, justify="right")
    for s in found:
        table.add_row(
            str(s.bucket_days),
            str(s.as_of),
            f"{s.iv:.1%}",
            "" if s.rank is None else f"{s.rank:.0f}",
            "" if s.percentile is None else f"{s.percentile:.0f}",
            f"{s.low:.1%}",
            f"{s.high:.1%}",
            str(s.days),
        )
    console.print(table)
    if any(s.rank is None for s in found):
        console.print("IV rank and IV percentile need 20 days of history.")


@app.command("strategies")
def strategies(as_json: bool = JSON_FLAG) -> None:
    """The options strategy catalog with each hypothesis."""
    from stonks.options.strategies import option_strategy_catalog

    if as_json:
        print_json(
            [
                {"id": sid, "structures": cls.structures, "hypothesis": cls.hypothesis}
                for sid, cls in option_strategy_catalog().items()
            ]
        )
        return
    for sid, cls in option_strategy_catalog().items():
        console.print(f"[bold]{sid}[/bold] ({', '.join(cls.structures)})")
        console.print(f"  {cls.hypothesis}")


@app.command("backtest")
def backtest(
    strategy: str = typer.Argument(..., help="an id from `stonks options strategies`"),
    underlyings: str = typer.Option(..., "--underlyings", callback=check_tickers),
    start: str = typer.Option(..., "--start"),
    end: str = typer.Option(..., "--end"),
    cash: float = typer.Option(100_000.0, "--cash"),
    validate: bool = typer.Option(False, "--validate", help="also run the survival checks"),
    trials: int = typer.Option(
        1,
        "--trials",
        help="trials run outside the ledger, for the deflated Sharpe (the ledger count is used when larger)",
    ),
) -> None:
    """Backtest an options strategy on the lake's chains. The run is one
    trial of the strategy in the trial ledger (``stonks lab verify <run>``
    reruns it), shown next to buy and hold of the underlyings."""
    from stonks.app.options import OptionsBacktestRequest
    from stonks.cli_common import call
    from stonks.lab.trials import starter

    first, last = require_day(start, "--start"), require_day(end, "--end")
    request = call(
        lambda: OptionsBacktestRequest(
            strategy=strategy,
            underlyings=split_csv(underlyings),
            start=first,
            end=last,
            cash=cash,
            validation=validate,
            trials=trials,
        )
    )
    view = call(lambda: _options_service().run_backtest(request, started_by=starter("cli")))
    console.print(
        f"{strategy}: {view.days} days, return {_pct(view.final_return)}, "
        f"Sharpe {_num(view.sharpe)} ({view.trials or 1} trials of this strategy so far), "
        f"max drawdown {_pct(view.max_drawdown)}, {view.fills} fills, {view.rejected} rejected"
    )
    if view.evidence_note is not None:
        console.print(f"[yellow]{view.evidence_note}[/yellow]")
    if view.benchmark is not None:
        b = view.benchmark
        console.print(
            f"  buy and hold of {', '.join(b.underlyings)}: return {_pct(b.final_return)}, "
            f"Sharpe {_num(b.sharpe)}, max drawdown {_pct(b.max_drawdown)}"
        )
    for report in view.validation:
        mark = "[green]pass[/green]" if report.passed else "[red]fail[/red]"
        metrics = ", ".join(f"{k} {v:.3g}" for k, v in report.metrics.items())
        console.print(f"  {report.test_id}: {mark} ({metrics})")
    if view.lab_run_id:
        console.print(f"  ledger run {view.lab_run_id} (stonks lab verify {view.lab_run_id})")


def _num(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def _options_service() -> Any:
    from stonks.app.options import OptionsService
    from stonks.app.portfolio import PortfolioService
    from stonks.cli_common import service

    return service(lambda ctx: OptionsService(ctx, None, PortfolioService(ctx)))[1]


def _pct(x: float | None) -> str:
    return "" if x is None else f"{x:.2%}"


@app.command("covered-calls")
def covered_calls(
    portfolio: str = typer.Option("pf_default", "--portfolio", help="portfolio id"),
    delta: float = typer.Option(0.30, "--delta", min=0.01, max=0.99),
    dte: int = typer.Option(30, "--dte", min=7, max=60, help="target days to expiry"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Covered call yield on a portfolio's holdings (research only)."""
    from stonks.cli_common import call

    view = call(lambda: _options_service().covered_calls(portfolio, delta=delta, dte=dte))
    if as_json:
        print_json(view)
        return
    table = Table(title=f"covered calls on {portfolio}: delta {delta:.2f}, about {dte} days")
    for col in ("underlying", "shares", "call", "days", "bid", "yield", "per year", "income"):
        table.add_column(col)
    for r in view.rows:
        if r.status in ("no_chain", "no_call"):
            reason = "no stored chain" if r.status == "no_chain" else "no liquid call"
            table.add_row(r.underlying, f"{r.shares:g}", reason, "", "", "", "", "")
            continue
        table.add_row(
            r.underlying,
            f"{r.shares:g}",
            r.contract_id or "",
            str(r.days or ""),
            f"{r.premium:.2f}" if r.premium is not None else "",
            _pct(r.premium_yield),
            _pct(r.annualized_yield),
            f"{r.income:,.2f}" + ("" if r.contracts else " (under 100 shares)"),
        )
    console.print(table)


@app.command("stress")
def stress(
    underlying: str = typer.Argument(..., help="e.g. AAPL.US"),
    structure: str = typer.Option(..., "--structure", help="see the console's structure list"),
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD; latest when unset"),
    dte: int = typer.Option(35, "--dte"),
    delta: float | None = typer.Option(None, "--delta"),
    as_json: bool = JSON_FLAG,
) -> None:
    """One structure repriced under spot moves and vol shifts."""
    from stonks.app.options import OptionPayoffRequest
    from stonks.cli_common import call

    request = call(
        lambda: OptionPayoffRequest(
            underlying=underlying,
            as_of=parse_day(as_of, "--as-of"),
            structure=structure,
            dte=dte,
            delta=delta,
        )
    )
    view = call(lambda: _options_service().payoff(request))
    if as_json:
        print_json(view)
        return
    if view.stress is None:
        console.print("[yellow]no spot to stress[/yellow]")
        return
    table = Table(title=f"{structure} on {underlying} {view.as_of}: profit now")
    table.add_column("spot move")
    for shift in view.stress.vol_shifts:
        table.add_column(f"vol {shift * 100:+.0f} pts", justify="right")
    for row in view.stress.rows:
        table.add_row(f"{row.spot_move:+.0%}", *(f"{p:,.2f}" for p in row.profits))
    console.print(table)


@app.command("surface")
def surface(
    underlying: str = typer.Argument(..., help="e.g. AAPL.US"),
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD; latest when unset"),
    as_json: bool = JSON_FLAG,
) -> None:
    """The day's volatility surface and its static no-arbitrage checks."""
    from stonks.cli import _open_lake, _settings
    from stonks.options.store import OptionStore
    from stonks.options.surface import surface_from_chain

    settings = _settings()
    with _open_lake(settings.lake.path) as lake:
        store = OptionStore(lake)
        day = store.latest_day(underlying, parse_day(as_of, "--as-of"))
        if day is None:
            raise typer.BadParameter(f"no stored option chain for {underlying}")
        snap = store.chain(underlying, day)
    fitted = surface_from_chain(snap)
    if fitted is None:
        raise typer.BadParameter(f"the {day} chain of {underlying} has no implied vols")
    report = fitted.arbitrage_check()
    if as_json:
        print_json(
            {
                "underlying": underlying,
                "day": day,
                "atm": [{"days": t * 365, "vol": vol} for t, vol in fitted.atm_term_structure()],
                "arbitrage_free": report.ok,
                "calendar": report.calendar,
                "butterfly": report.butterfly,
            }
        )
        return
    table = Table(title=f"{underlying} {day}: at-the-money vol by expiry")
    table.add_column("days", justify="right")
    table.add_column("vol", justify="right")
    table.add_column("checks")
    failing = set(report.failing_slices)
    for t, vol in fitted.atm_term_structure():
        mark = "[red]fails[/red]" if t in failing else "[green]pass[/green]"
        table.add_row(f"{t * 365:.0f}", f"{vol:.1%}", mark)
    console.print(table)
    for c in report.calendar:
        console.print(
            f"  calendar: total variance falls from {c.time * 365:.0f} to "
            f"{c.next_time * 365:.0f} days at log-moneyness {c.log_moneyness:+.2f}"
        )
    for b in report.butterfly:
        console.print(
            f"  butterfly: negative density at {b.time * 365:.0f} days, "
            f"log-moneyness {b.log_moneyness:+.2f}"
        )
    if report.ok:
        console.print("[green]no static arbitrage found[/green]")


# ---- strategies that run each day (REQ-LEAD-OPT-1) --------------------------------------

_RUN_USER = typer.Option(..., "--user", help="whose strategies (email or id)")


def _runs(user: str) -> tuple[Any, Any]:
    from stonks.app.option_strategies import OptionStrategyService
    from stonks.auth.principal import ROLE_SCOPES, Principal
    from stonks.cli import _halt_scope
    from stonks.cli_common import service

    context, runs = service(OptionStrategyService)
    person = _halt_scope(context, user)
    return runs, Principal.create(
        user_id=person.user_id,
        kind=person.kind,
        role=person.role,
        scopes=ROLE_SCOPES[person.role],
        mfa_fresh=False,
        via="cli",
    )


def _print_day(view: dict[str, Any]) -> None:
    if view["skipped"]:
        console.print("no options strategy is running")
    for run_id, detail in view["detail"].items():
        why = f": {detail['reason']}" if detail.get("reason") else ""
        console.print(
            f"{run_id} {detail['strategy']}: {detail['status']}{why}, {detail['filled']} filled,"
            f" {detail['tickets']} new"
        )


def _print_run(run: Any) -> None:
    where = "paper" if run.paper else "REAL MONEY"
    console.print(
        f"[bold]{run.id}[/bold] {run.strategy} on {', '.join(run.underlyings)}: {run.status},"
        f" {where}, in {run.portfolio_name} ({run.portfolio_id})"
    )
    if run.days:
        last = run.days[0]
        equity = "" if last.equity is None else f", worth {last.equity:,.2f} {run.currency}"
        why = f": {last.reason}" if last.reason else ""
        console.print(f"  {last.as_of} {last.status}{why}, {last.orders} orders{equity}")
        for reason in last.dropped:
            console.print(f"  not ordered: {reason}")
    if run.paper:
        for step in run.evidence:
            console.print(f"  {'[green]yes[/green]' if step.done else 'not yet'}: {step.text}")


@app.command("runs")
def runs(
    user: str = _RUN_USER,
    portfolio: str | None = typer.Option(None, "--portfolio", help="only this portfolio"),
    as_json: bool = JSON_FLAG,
) -> None:
    """A person's options strategies that run each day, and what each still
    needs before real money."""
    from stonks.cli_common import call

    service, who = _runs(user)
    found = call(lambda: service.runs(who, portfolio_id=portfolio))
    if as_json:
        print_json([r.model_dump(mode="json") for r in found])
        return
    if not found:
        console.print("no options strategy runs yet")
    for run in found:
        _print_run(run)


@app.command("paper-start")
def paper_start(
    strategy: str = typer.Argument(..., help="an id from `stonks options strategies`"),
    user: str = _RUN_USER,
    underlyings: str = typer.Option(..., "--underlyings", callback=check_tickers),
    params: str | None = typer.Option(None, "--params", callback=json_object, help="JSON object"),
    portfolio: str | None = typer.Option(
        None, "--portfolio", help="a simulated portfolio; a new one is made without it"
    ),
    cash: float = typer.Option(100_000.0, "--cash", min=1.0, help="US dollars in the new one"),
) -> None:
    """Run an options strategy on paper each day, through the same checks
    and tickets as real money. Real money starts in the web app only."""
    from stonks.app.option_strategies import StartPaperRun
    from stonks.cli_common import call

    service, who = _runs(user)
    _print_run(
        call(
            lambda: service.start_paper(
                who,
                StartPaperRun(
                    strategy=strategy,
                    underlyings=split_csv(underlyings),
                    params=json.loads(params) if params else None,
                    portfolio_id=portfolio,
                    cash=cash,
                ),
            )
        )
    )


@app.command("paper-stop")
def paper_stop(
    run: str = typer.Argument(..., help="a run id from `stonks options runs`"),
    user: str = _RUN_USER,
    reason: str = typer.Option(..., "--reason", help="why (kept with the run)"),
) -> None:
    """Stop an options strategy. Nothing new opens, and its open positions
    still close before their expiry."""
    from stonks.app.option_strategies import StopRun
    from stonks.cli_common import call

    service, who = _runs(user)
    _print_run(call(lambda: service.stop(who, run, StopRun(reason=reason))))


@app.command("paper-day")
@through_app(app_writes.options_paper_day)
def paper_day(
    as_of: str | None = typer.Option(
        None, "--as-of", help="YYYY-MM-DD, default the last closed session"
    ),
) -> None:
    """Run one day of every running options strategy now (the
    ``options_strategies`` job). A day is done once."""
    from stonks.app.option_strategies import OptionStrategyService
    from stonks.cli_common import call, service, shell_principal

    day = parse_day(as_of, "--as-of")
    _, strategies = service(OptionStrategyService)
    view = call(lambda: strategies.run_day(shell_principal(), day))
    _print_day(view.model_dump())
    if view.failed:
        raise typer.Exit(1)
