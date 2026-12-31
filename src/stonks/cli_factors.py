"""``stonks factors``: the factor library, formula checks, values at a date,
tear sheets, rank tests and dataset exports (roadmap 22.2, 22.3, 22.8,
REQ-LEAD-RANK-7).

Mounted by :mod:`stonks.cli`. Research only: the commands read the lake and
write nothing but the files you name and the panel cache."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_calendars import cli_principal, own_rankings
from stonks.cli_common import (
    JSON_FLAG,
    call,
    check_tickers,
    console,
    err_console,
    print_json,
    require_day,
)
from stonks.cli_forward import through_app

app = typer.Typer(
    help="Factors: the library, formula checks, values, tear sheets and datasets",
    no_args_is_help=True,
)


_TICKERS = typer.Option(None, "--tickers", callback=check_tickers, help="comma-separated tickers")
_UNIVERSE = typer.Option(None, "--universe-id", help="a stored universe (point-in-time members)")


def _ints(value: str, flag: str) -> list[int]:
    try:
        return [int(v) for v in value.split(",") if v.strip()]
    except ValueError:
        raise typer.BadParameter(
            "expected comma-separated whole numbers", param_hint=flag
        ) from None


def _service() -> Any:
    from stonks.app.factors import FactorService

    return cli_common.service(FactorService, migrate_state=False)[1]


_USER = typer.Option(
    None, "--user", help="whose ranking system it is (email or id); default: the owner"
)


def _universe(tickers: str | None, universe_id: str | None) -> dict[str, Any]:
    from stonks.cli import _parse_tickers

    names = _parse_tickers(tickers)
    return {"universe": names or None, "universe_id": universe_id}


def _fmt(x: float | None, spec: str = "{:+.4f}") -> str:
    return "-" if x is None else spec.format(x)


@app.command("list")
def list_factors(
    family: str | None = typer.Option(None, "--family", help="e.g. momentum, value, kbar"),
    set_name: str | None = typer.Option(
        None, "--set", help="alpha158, classic, fundamentals, published or setups"
    ),
    kind: str | None = typer.Option(None, "--kind", help="expression, fundamental or screen"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Every library factor, or one family, set or kind."""
    view = call(lambda: _service().catalog(family=family, set=set_name, kind=kind))
    if as_json:
        print_json(view)
        return
    table = Table(title=f"{len(view.factors)} factors")
    for col in ("id", "set", "family", "dir", "warm-up", "description"):
        table.add_column(col)
    for f in view.factors:
        table.add_row(
            f.id,
            f.set or "",
            f.family,
            "+1" if f.direction > 0 else "-1",
            str(f.lookback_bars),
            f.description,
        )
    console.print(table)
    console.print("sets: " + ", ".join(f"{s.name} ({s.count})" for s in view.sets))


@app.command("show")
def show(
    factor_id: str = typer.Argument(..., help="a library factor id"), as_json: bool = JSON_FLAG
) -> None:
    """One factor: formula, family, direction, hypothesis and warm-up."""
    f = call(lambda: _service().get(factor_id))
    if as_json:
        print_json(f)
        return
    console.print(f"[bold]{f.id}[/bold] ({f.set}, {f.family}, {f.kind})")
    console.print(f.description)
    if f.expression:
        console.print(f"formula: {f.expression}")
    console.print(
        f"direction: {'+1' if f.direction > 0 else '-1'}, warm-up: {f.lookback_bars} bars"
    )
    console.print(f"asset classes: {', '.join(f.asset_classes)}")
    if f.hypothesis:
        console.print(f"hypothesis: {f.hypothesis}")
    if f.provenance:
        p = f.provenance
        console.print(f"source: {p.paper}")
        console.print(
            f"sample {p.sample_start} to {p.sample_end}, published {p.published}; "
            f"reported: {p.reported}"
        )


@app.command("check")
def check(
    expression: str = typer.Argument(..., help="a formula, e.g. '$close/Ref($close,20)-1'"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Check a formula: it must parse and be point in time."""
    from stonks.app.factors import ExpressionCheckRequest

    view = call(lambda: _service().check_expression(ExpressionCheckRequest(expression=expression)))
    if as_json:
        print_json(view)
        if not view.ok:
            raise typer.Exit(code=1)
        return
    if not view.ok:
        err_console.print(f"[red]not a valid factor:[/red] {view.error}")
        raise typer.Exit(code=1)
    console.print(f"ok: {view.canonical} (warm-up {view.lookback_bars} bars)")


@app.command("values")
def values(
    factor: str = typer.Argument(
        ..., help="a library factor id, a formula or a ranking system (rks_...)"
    ),
    as_of: str = typer.Option(..., "--as-of", help="YYYY-MM-DD"),
    tickers: str | None = _TICKERS,
    universe_id: str | None = _UNIVERSE,
    user: str | None = _USER,
    top: int = typer.Option(20, "--top", min=1, help="rows to print"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Factor values across a universe at a date, best first."""
    from stonks.app.factors import FactorValuesRequest

    def run() -> Any:
        request = FactorValuesRequest(
            factor=own_rankings(factor, user),
            as_of=require_day(as_of, "--as-of"),
            **_universe(tickers, universe_id),
        )
        return _service().values(request)

    view = call(run)
    if as_json:
        print_json(view)
        return
    table = Table(title=f"{view.factor_id} on {view.as_of}")
    for col in ("rank", "ticker", "value"):
        table.add_column(col)
    for v in view.values[:top]:
        table.add_row(str(v.rank), v.ticker, f"{v.value:.6g}")
    console.print(table)
    if view.missing:
        console.print(f"no value: {', '.join(view.missing)}")


@app.command("sources")
def sources(
    factor: str = typer.Argument(
        ..., help="a library factor id, a formula or a ranking system (rks_...)"
    ),
    ticker: str = typer.Option(..., "--ticker", help="one ticker, e.g. AAPL.US"),
    as_of: str = typer.Option(..., "--as-of", help="YYYY-MM-DD"),
    user: str | None = _USER,
    periods: int = typer.Option(2, "--periods", min=1, max=12, help="newest periods per frequency"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Where the statement values behind one name's factor value came from:
    the SEC filing or the vendor, with the evidence grade."""
    from stonks.app.factors import FactorSourcesRequest

    def run() -> Any:
        request = FactorSourcesRequest(
            factor=own_rankings(factor, user),
            ticker=ticker,
            as_of=require_day(as_of, "--as-of"),
            periods=periods,
        )
        return _service().value_sources(request)

    view = call(run)
    if as_json:
        print_json(view)
        return
    if not view.statements:
        console.print(f"{view.factor_id} reads no statements")
        return
    if not view.sources:
        console.print(f"no statement values for {view.ticker} on {view.as_of}")
        return
    table = Table(title=f"Sources of {view.factor_id} for {view.ticker} on {view.as_of}")
    for col in ("statement", "period", "item", "source", "filing", "filed", "grade"):
        table.add_column(col)
    for s in view.sources:
        table.add_row(
            s.statement,
            f"{s.period_end} {s.frequency}",
            s.line_item,
            s.source,
            s.accession_number or "",
            str(s.filing_date or ""),
            s.grade or "",
        )
    console.print(table)


@app.command("tearsheet")
def tearsheet(
    factor: str = typer.Argument(
        ..., help="a library factor id, a formula or a ranking system (rks_...)"
    ),
    start: str = typer.Option(..., "--start", help="YYYY-MM-DD"),
    end: str = typer.Option(..., "--end", help="YYYY-MM-DD"),
    tickers: str | None = _TICKERS,
    universe_id: str | None = _UNIVERSE,
    user: str | None = _USER,
    interval: str = typer.Option("1d", "--interval"),
    horizons: str = typer.Option("1,5,21", "--horizons", help="forward-return horizons in bars"),
    every_bars: int = typer.Option(5, "--every-bars", min=1, help="sample every N bars"),
    quantiles: int = typer.Option(5, "--quantiles", min=2, max=20),
    json_path: str | None = typer.Option(None, "--json", help="write the tear sheet as JSON"),
    html_path: str | None = typer.Option(None, "--html", help="write the tear sheet as HTML"),
) -> None:
    """A factor tear sheet: IC by horizon, sector, asset class and size,
    returns per quantile, alpha and beta, monthly IC and turnover."""
    from stonks.app.factors import FactorTearSheetRequest
    from stonks.reporting.factors import render_factor_page

    def run() -> Any:
        request = FactorTearSheetRequest(
            factor=own_rankings(factor, user),
            start=require_day(start, "--start"),
            end=require_day(end, "--end"),
            interval=interval,
            horizons=_ints(horizons, "--horizons"),
            every_bars=every_bars,
            n_quantiles=quantiles,
            **_universe(tickers, universe_id),
        )
        return _service().compute_tearsheet(request)

    sheet = call(run)
    if json_path is not None:
        Path(json_path).write_text(json.dumps(sheet.to_dict(), indent=2), encoding="utf-8")
    if html_path is not None:
        Path(html_path).write_text(render_factor_page(sheet), encoding="utf-8")
    _print_sheet(sheet)


def _print_evidence(evidence: dict[str, Any], coverage: list[dict[str, Any]]) -> None:
    """The evidence lines of a tear sheet or a bench (REQ-LEAD-HIST-2 to -4)."""
    if evidence.get("sentence"):
        console.print(f"evidence: {evidence['sentence']}")
    for kind in ("statements", "sectors", "estimates"):
        rows = evidence.get(kind) or []
        if rows:
            parts = []
            for row in rows:
                total = row["total"] or 1
                mix = ", ".join(
                    f"{g.replace('_', ' ')} {n / total:.0%}" for g, n in row["counts"].items()
                )
                parts.append(f"{row['year']} ({mix})")
            console.print(f"  {kind}: " + ", ".join(parts))
    non_us = evidence.get("non_us")
    if non_us:
        console.print(f"  {non_us['sentence']}")
    short = [c for c in coverage if c.get("warn")]
    if short:
        years = ", ".join(str(c["year"]) for c in short)
        console.print(f"  delisted names have values less often in {years}")


def _print_sheet(sheet: Any) -> None:
    head = (
        f"{sheet.factor['id']}: {sheet.window[0]} to {sheet.window[1]}, {sheet.n_tickers} tickers"
    )
    if sheet.status != "ok":
        console.print(f"{head}\n{sheet.status}: {sheet.note}")
        return
    table = Table(title=head)
    for col in ("horizon", "dates", "mean IC", "ICIR", "t (HAC)", "top-bottom"):
        table.add_column(col)
    for h in sheet.horizons:
        table.add_row(
            str(h.horizon),
            str(h.n_dates),
            _fmt(h.mean_ic),
            _fmt(h.icir, "{:+.3f}"),
            _fmt(h.t_stat_hac, "{:+.2f}"),
            _fmt(h.spread_mean, "{:+.3%}"),
        )
    console.print(table)
    ab = sheet.alpha_beta
    console.print(
        f"alpha {_fmt(ab.alpha_annual, '{:+.2%}')} a year (t {_fmt(ab.alpha_t, '{:+.2f}')}), "
        f"beta {_fmt(ab.beta, '{:+.2f}')}, coverage {_fmt(sheet.coverage, '{:.0%}')}, "
        f"top-bucket turnover {_fmt(sheet.top_quantile_turnover, '{:.2f}')}"
    )
    if sheet.tied_dates:
        from stonks.stats.buckets import tied_note

        console.print(tied_note(sheet.tied_dates, sheet.n_dates))
    for key, groups in sheet.ic_by_group.items():
        parts = ", ".join(f"{g.group} {_fmt(g.mean_ic, '{:+.3f}')}" for g in groups)
        console.print(f"IC by {key.replace('_', ' ')}: {parts}")
    _print_evidence(sheet.evidence, sheet.coverage_by_year)
    source = sheet.factor.get("provenance")
    if source:
        console.print(
            f"source: {source['paper']} (sample {source['sample_start']} to "
            f"{source['sample_end']}, published {source['published']})"
        )
        for p in sheet.periods:
            console.print(
                f"  {p.period.replace('_', ' ')}: {p.n_dates} dates, mean IC "
                f"{_fmt(p.mean_ic, '{:+.3f}')}, t {_fmt(p.t_stat_hac, '{:+.2f}')}"
            )


@app.command("ranktest")
@through_app(app_writes.rank_test)
def ranktest(
    factor: str = typer.Argument(
        ..., help="a library factor id, a formula or one of your ranking systems (rks_...)"
    ),
    start: str = typer.Option(..., "--start", help="YYYY-MM-DD"),
    end: str = typer.Option(..., "--end", help="YYYY-MM-DD"),
    tickers: str | None = _TICKERS,
    universe_id: str | None = _UNIVERSE,
    interval: str = typer.Option("1d", "--interval"),
    buckets: int = typer.Option(10, "--buckets", help="5, 10 or 20"),
    every_bars: int = typer.Option(21, "--every-bars", min=1, help="decide every N bars"),
    benchmark: str = typer.Option("auto", "--benchmark", help="a ticker, EW, auto or none"),
    cash: float = typer.Option(1_000_000.0, "--cash", help="starting money of each bucket"),
    currency: str | None = typer.Option(
        None,
        "--currency",
        help="what --cash is counted in, refused when the names trade in another",
    ),
    no_record: bool = typer.Option(
        False, "--no-record", help="do not count the test in the trial ledger"
    ),
    json_path: str | None = typer.Option(None, "--json", help="write the result as JSON"),
    compare_universe: str | None = typer.Option(
        None,
        "--compare-universe",
        help="run the same test on this stored universe too and show both side by side",
    ),
    user: str | None = _USER,
) -> None:
    """A rank test: the names in buckets by the factor on each decision
    bar, each bucket a book with the backtest's costs. Yearly return,
    excess over the equal-weight universe and the benchmark, names and
    turnover, for the whole window and each half. Windows stop the day
    before the lab's lockbox, and the result counts the rank tests so far
    of this factor, or of the ranking system and its copies. Up to 5,000
    names on daily bars; a big test waits for free memory first."""
    from stonks.app.factors import FactorService, RankTestRequest

    if buckets not in (5, 10, 20):
        raise typer.BadParameter("choose 5, 10 or 20", param_hint="--buckets")

    def run() -> Any:
        request = RankTestRequest(
            factor=factor,
            start=require_day(start, "--start"),
            end=require_day(end, "--end"),
            interval=interval,
            n_buckets=buckets,  # type: ignore[arg-type]  # checked above
            every_bars=every_bars,
            benchmark=benchmark,
            cash=cash,
            currency=currency,
            record=not no_record,
            **_universe(tickers, universe_id),
        )
        context, service = cli_common.service(FactorService)
        owner = cli_principal(context, user).user_id
        cli_common.wait_for_memory(service.rank_test_size(request))
        if compare_universe is not None:
            return service.rank_test_pair(request, compare_universe, owner_id=owner)
        return service.rank_test(request, owner_id=owner)

    out = call(run)
    if compare_universe is not None:
        first, second = out
        if json_path is not None:
            payload = {"first": first.to_dict(), "second": second.to_dict()}
            Path(json_path).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        _print_side_by_side(factor, first, second)
        return
    if json_path is not None:
        Path(json_path).write_text(json.dumps(out.to_dict(), indent=2), encoding="utf-8")
    _print_rank_test(factor, out)


def _universe_label(result: Any, fallback: str) -> str:
    return result.universe_id or fallback


def _print_side_by_side(factor: str, a: Any, b: Any) -> None:
    from stonks.lab.rank_test import side_by_side

    left, right = _universe_label(a, "tickers"), _universe_label(b, "second")
    for r in (a, b):
        if r.status != "ok":
            console.print(f"{_universe_label(r, 'tickers')}: {r.status}: {r.note}")
    if a.status != "ok" or b.status != "ok":
        return
    rows = side_by_side(a, b)
    console.print(f"A is {left}, B is {right}: the same factor, window, buckets and costs")
    for period in ("whole", "first_half", "second_half"):
        table = Table(
            title=f"{factor}: {a.window[0]} to {a.window[1]} ({period.replace('_', ' ')})"
        )
        for col in (
            "bucket",
            "yearly A",
            "yearly B",
            "vs universe A",
            "vs universe B",
            "names A",
            "names B",
        ):
            table.add_column(col)
        for row in (r for r in rows if r.period == period):
            table.add_row(
                row.bucket,
                _fmt(_finite(row.yearly_a), "{:+.2%}"),
                _fmt(_finite(row.yearly_b), "{:+.2%}"),
                _fmt(_finite(row.excess_universe_a), "{:+.2%}"),
                _fmt(_finite(row.excess_universe_b), "{:+.2%}"),
                _fmt(_finite(row.names_a), "{:.1f}"),
                _fmt(_finite(row.names_b), "{:.1f}"),
            )
        console.print(table)
    for r in (a, b):
        console.print(
            f"{_universe_label(r, 'tickers')}: top less bottom "
            f"{_fmt(_finite(r.spread.get('whole')), '{:+.2%}')} a year, "
            f"{_trials_text(r)}"
        )


def _trials_text(result: Any) -> str:
    n = result.trials
    return f"rank tests of this factor so far: {'unknown' if n is None else n}"


@app.command("ranktest-verify")
def ranktest_verify(
    run_id: str = typer.Argument(..., help="the lab run id of a stored rank test"),
    tolerance: float = typer.Option(
        1e-9, "--tolerance", min=0.0, help="largest change of a figure that is not drift"
    ),
    json_path: str | None = typer.Option(None, "--json", help="write the check as JSON"),
) -> None:
    """Run a stored rank test again on today's data (REQ-LEAD-RANK-10): the
    same numbers, or the tickers whose data changed and how far each figure
    moved. The rerun is not counted as a new trial. Exit code 1 when a
    figure moved."""
    check = call(lambda: _service().verify_rank_test(run_id, tolerance=tolerance))
    if json_path is not None:
        Path(json_path).write_text(json.dumps(check.to_dict(), indent=2), encoding="utf-8")
    code = {True: "changed", False: "unchanged", None: "unknown"}[check.code_changed]
    console.print(
        f"{check.factor}: {check.window[0]} to {check.window[1]}, run {check.run_id}, code {code}"
    )
    if check.data_changed:
        console.print(f"data changed for {', '.join(check.changed_tickers)}")
    else:
        console.print("data unchanged")
    if not check.moved:
        console.print("same numbers")
    else:
        _print_drifts(check.drifts)
    if check.moved:
        raise typer.Exit(1)


def _print_drifts(drifts: Any) -> None:
    table = Table(title=f"{len(drifts)} figures moved")
    for col in ("figure", "stored", "now", "change"):
        table.add_column(col)
    for d in drifts:
        table.add_row(
            d.name,
            _fmt(d.stored, "{:+.6f}"),
            _fmt(d.current, "{:+.6f}"),
            "-" if d.change == float("inf") else f"{d.change:.6f}",
        )
    console.print(table)


def _print_rank_test(factor: str, result: Any) -> None:
    head = f"{factor}: {result.window[0]} to {result.window[1]}, {result.n_decisions} decisions"
    if result.status != "ok":
        console.print(f"{head}\n{result.status}: {result.note}")
        return
    if result.note:
        console.print(result.note)
    for i, period in enumerate(("whole", "first_half", "second_half")):
        table = Table(title=f"{head} ({period.replace('_', ' ')})")
        for col in ("bucket", "yearly", "vs universe", "vs benchmark", "names", "turnover", "cost"):
            table.add_column(col)
        rows = [(str(b.bucket), b.periods[i]) for b in result.buckets]
        rows.append(("universe", result.universe[i]))
        for label, p in rows:
            if label == str(result.top_bucket):
                label += " (top)"
            table.add_row(
                label,
                _fmt(p.yearly_return, "{:+.2%}"),
                _fmt(p.excess_universe, "{:+.2%}"),
                _fmt(_finite(p.excess_benchmark), "{:+.2%}"),
                _fmt(_finite(p.names), "{:.1f}"),
                _fmt(_finite(p.turnover), "{:.2f}"),
                _fmt(_finite(p.costs), "{:.2%}"),
            )
        console.print(table)
        console.print(
            f"top less bottom {_fmt(_finite(result.spread.get(period)), '{:+.2%}')} a year "
            f"({_trials_text(result)}), "
            f"benchmark {result.benchmark or 'none'} "
            f"{_fmt(_finite(result.benchmark_return.get(period)), '{:+.2%}')} a year"
        )
    capacity = getattr(result, "capacity", None)
    if capacity is not None:
        money = f"{capacity.tested_cash:,.0f} {capacity.currency or ''}".strip()
        console.print(f"Top bucket at {money}: {capacity.note}")


def _finite(x: float | None) -> float | None:
    return x if x is not None and x == x and abs(x) != float("inf") else None


@app.command("bench")
@through_app(app_writes.factor_bench)
def bench(
    factors: str = typer.Argument(
        "classic,fundamentals,published,setups",
        help="sets, ids and formulas, or 'all' for the whole library",
    ),
    start: str = typer.Option(..., "--start", help="YYYY-MM-DD"),
    end: str = typer.Option(..., "--end", help="YYYY-MM-DD"),
    tickers: str | None = _TICKERS,
    universe_id: str | None = _UNIVERSE,
    user: str | None = _USER,
    interval: str = typer.Option("1d", "--interval"),
    horizon: int = typer.Option(21, "--horizon", min=1, help="forward-return horizon in bars"),
    horizons: str = typer.Option(
        "1,5,21,63", "--horizons", help="more horizons to show beside it, never tested"
    ),
    every_bars: int = typer.Option(5, "--every-bars", min=1, help="sample every N bars"),
    q: float = typer.Option(0.1, "--q", min=0.001, max=0.5, help="false discovery rate"),
    no_record: bool = typer.Option(
        False, "--no-record", help="do not count the factors in the trial ledger"
    ),
    json_path: str | None = typer.Option(None, "--json", help="write the result as JSON"),
) -> None:
    """Score every factor on a universe, label each alive, reversed or dead
    with Benjamini-Hochberg, and count each one in the trial ledger. Shows
    the yearly return before and after costs, and which factors make the same
    bet. Windows stop the day before the lab's lockbox. A big bench waits for
    free memory first."""
    from stonks.app.factors import FactorBenchRequest

    def run() -> Any:
        request = FactorBenchRequest(
            factors=own_rankings(factors, user),
            start=require_day(start, "--start"),
            end=require_day(end, "--end"),
            interval=interval,
            horizon=horizon,
            horizons=_ints(horizons, "--horizons"),
            every_bars=every_bars,
            q=q,
            record=not no_record,
            **_universe(tickers, universe_id),
        )
        service = _service()
        cli_common.wait_for_memory(service.bench_size(request))
        return service.bench(request)

    result = call(run)
    if json_path is not None:
        Path(json_path).write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    if result.status != "ok":
        console.print(f"{result.status}: {result.note}")
        return
    table = Table(title=f"{len(result.rows)} factors, h={result.horizon}, FDR q={result.q}")
    for col in (
        "factor",
        "family",
        "dir",
        "dates",
        "mean IC",
        "t (HAC)",
        "p",
        "label",
        "a year",
        "after costs",
        "after pub.",
    ):
        table.add_column(col)
    order = {"alive": 0, "reversed": 1, "dead": 2, "n/a": 3}
    for r in sorted(result.rows, key=lambda r: (order[r.label], r.p_value)):
        table.add_row(
            r.factor_id,
            r.family,
            "+1" if r.direction > 0 else "-1",
            str(r.n_dates),
            _fmt(r.mean_ic),
            _fmt(r.t_stat_hac, "{:+.2f}"),
            _fmt(r.p_value, "{:.3f}"),
            r.label,
            _fmt(_finite(r.costs.gross_annual) if r.costs else None, "{:+.1%}"),
            _fmt(_finite(r.costs.net_annual) if r.costs else None, "{:+.1%}"),
            _fmt(r.post_publication_ic),
        )
    console.print(table)
    counts = result.counts()
    console.print(", ".join(f"{k} {v}" for k, v in counts.items()))
    if result.lockbox_start:
        console.print(f"stopped on {result.window[1]}, before the lockbox ({result.lockbox_start})")
    for group in result.groups:
        alike = ", ".join(f"{m.factor_id} {m.likeness:.2f}" for m in group.members)
        console.print(f"same bet as {group.lead}: {alike}")
    for r in (r for r in result.rows if r.note):
        console.print(f"{r.factor_id}: {r.note}")
    _print_evidence(result.evidence, [])
    short = [r for r in result.rows if r.delisted_gap_years]
    for r in short:
        years = ", ".join(str(y) for y in r.delisted_gap_years)
        console.print(f"{r.factor_id}: delisted names lack values in {years}")
    if result.run_id:
        console.print(
            f"trial ledger: run {result.run_id}, {result.n_trials_family} factors benched so far"
        )
    elif not no_record:
        console.print("these tries could not be counted in the trial ledger")


@app.command("dataset")
def dataset(
    factors: str = typer.Argument(
        ..., help="sets, ids, formulas and ranking systems, e.g. 'alpha158,mom_12_1'"
    ),
    start: str = typer.Option(..., "--start", help="YYYY-MM-DD"),
    end: str = typer.Option(..., "--end", help="YYYY-MM-DD"),
    out: str = typer.Option(..., "--out", help="a .parquet or .csv file"),
    tickers: str | None = _TICKERS,
    universe_id: str | None = _UNIVERSE,
    user: str | None = _USER,
    interval: str = typer.Option("1d", "--interval"),
    label_horizon: int = typer.Option(1, "--label-horizon", min=1, help="bars of the label"),
    no_label: bool = typer.Option(False, "--no-label", help="leave the label out"),
    normalize: str = typer.Option(
        "none",
        "--normalize",
        help="none, rank or zscore: rescale each factor across the names of each date",
    ),
) -> None:
    """Export factor values and a next-open label per date and ticker, the
    table a model trains on."""
    from stonks.app.factors import FactorDatasetRequest
    from stonks.factors.dataset import Normalization

    target = Path(out)
    if target.suffix.lower() not in (".parquet", ".csv"):
        raise typer.BadParameter("use a .parquet or .csv file", param_hint="--out")

    def run() -> Any:
        request = FactorDatasetRequest(
            factors=own_rankings(factors, user),
            start=require_day(start, "--start"),
            end=require_day(end, "--end"),
            interval=interval,
            label_horizon=None if no_label else label_horizon,
            normalize=cast(Normalization, normalize),
            **_universe(tickers, universe_id),
        )
        return _service().dataset(request)

    from stonks.factors.dataset import write_dataset

    frame = call(run)
    write_dataset(frame, target)
    console.print(f"wrote {len(frame)} rows x {len(frame.columns)} columns to {target}")


from stonks.cli_ranking_models import app as ranking_model_app  # noqa: E402
from stonks.cli_rankings import app as ranking_app  # noqa: E402
from stonks.cli_rankings import rank_gap  # noqa: E402

app.add_typer(ranking_app, name="ranking")
app.add_typer(ranking_model_app, name="ranking-model")
app.command("rank-gap")(rank_gap)
