"""``stonks factors ranking``: keep ranking systems and score a universe
with one (REQ-LEAD-RANK-1). Mounted by :mod:`stonks.cli_factors`.

A ranking system is a tree of factors or formulas with weights, groups and
directions, given as JSON, for example::

    {"root": {"children": [
        {"factor": "mom_12_1", "weight": 2},
        {"kind": "group", "name": "Value", "children": [
            {"factor": "$close", "direction": "lower"}]}]},
     "missing": "middle"}

Commands act as the owner unless ``--user`` names someone. They open the
lake, so while ``stonks serve`` runs the writes go through the app."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_calendars import call, cli_principal, own_rankings
from stonks.cli_common import JSON_FLAG, check_tickers, console, print_json, require_day
from stonks.cli_forward import through_app

app = typer.Typer(help="Ranking systems: weighted trees of factors", no_args_is_help=True)

_USER = typer.Option(None, "--user", help="act as this user (email or id); default: the owner")
_SPEC = typer.Option(None, "--spec", help="the tree as JSON (see stonks factors ranking --help)")
_FILE = typer.Option(None, "--file", help="read the tree from this JSON file")


def read_spec(spec: str | None, file: Path | None) -> dict[str, Any] | None:
    """The tree from ``--spec`` or ``--file`` (one of them), or ``None``."""
    if spec is not None and file is not None:
        raise typer.BadParameter("give --spec or --file, not both", param_hint="--spec")
    if file is not None:
        try:
            spec = file.read_text(encoding="utf-8")
        except OSError as exc:
            raise typer.BadParameter(f"cannot read {file}: {exc}", param_hint="--file") from None
    if spec is None:
        return None
    try:
        body = json.loads(spec)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"not JSON: {exc}", param_hint="--spec") from None
    if not isinstance(body, dict):
        raise typer.BadParameter("must be a JSON object", param_hint="--spec")
    return body


@contextmanager
def _service() -> Iterator[tuple[Any, Any]]:
    from stonks.app.ranking import RankingService

    context = cli_common.shell_context(migrate_lake=True)
    yield context, RankingService(context)


@app.command("list")
def list_rankings(user: str | None = _USER, as_json: bool = JSON_FLAG) -> None:
    """Your ranking systems."""
    with _service() as (context, service):
        systems = call(lambda: service.list(cli_principal(context, user)))
    if as_json:
        print_json(systems)
        return
    if not systems:
        console.print("no ranking systems")
        return
    table = Table(title="ranking systems")
    for col in ("id", "name", "factors", "missing", "updated"):
        table.add_column(col)
    for s in systems:
        table.add_row(
            s.id, s.name, str(s.factor_count), s.spec.missing, s.updated_at.isoformat()[:16]
        )
    console.print(table)


@app.command("show")
def show(
    ranking_id: str = typer.Argument(...),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """One ranking system with its tree as JSON."""
    with _service() as (context, service):
        saved = call(lambda: service.get(cli_principal(context, user), ranking_id))
    if as_json:
        print_json(saved)
        return
    console.print(f"{saved.id}  {saved.name}  ({saved.factor_count} factors)")
    print_json(saved.spec)


@app.command("versions")
def versions(
    ranking_id: str = typer.Argument(...),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """Every version of a ranking system and the strategies that hold one.
    Name a version as rks_...@3 wherever a factor id goes."""
    with _service() as (context, service):
        found = call(lambda: service.history(cli_principal(context, user), ranking_id))
    if as_json:
        print_json(found)
        return
    table = Table(title=f"versions of {ranking_id}")
    for col in ("version", "saved", "factors", "held by"):
        table.add_column(col)
    for v in found.versions:
        held = ", ".join(u.strategy_id for u in found.used_by if u.version == v.version)
        table.add_row(
            f"{v.version}{' (current)' if v.version == found.current else ''}",
            v.created_at.isoformat()[:16],
            str(v.factor_count),
            held or "-",
        )
    console.print(table)


@app.command("save")
@through_app(app_writes.ranking_save)
def save(
    name: str = typer.Argument(..., help="a name, unique among your ranking systems"),
    spec: str | None = _SPEC,
    file: Path | None = _FILE,
    copy_of: str | None = typer.Option(
        None,
        "--copy-of",
        help="one of your ranking systems this is a copy of: their rank tests count together",
    ),
    user: str | None = _USER,
) -> None:
    """Save a ranking system of up to 50 factors or formulas."""
    from stonks.app.ranking import RankingSystemCreate

    tree = read_spec(spec, file)
    if tree is None and copy_of is None:
        raise typer.BadParameter(
            "give the tree with --spec or --file, or a system with --copy-of", param_hint="--spec"
        )
    body = call(
        lambda: RankingSystemCreate.model_validate({"name": name, "spec": tree, "copy_of": copy_of})
    )
    with _service() as (context, service):
        saved = call(lambda: service.create(cli_principal(context, user), body))
    console.print(f"saved {saved.id} ({saved.name}, {saved.factor_count} factors)")


@app.command("delete")
@through_app(app_writes.ranking_delete)
def delete(ranking_id: str = typer.Argument(...), user: str | None = _USER) -> None:
    """Delete one of your ranking systems."""
    with _service() as (context, service):
        call(lambda: service.delete(cli_principal(context, user), ranking_id))
    console.print(f"deleted {ranking_id}")


@app.command("scores")
def scores(
    ranking_id: str = typer.Argument(...),
    as_of: str = typer.Option(..., "--as-of", help="score on this day (YYYY-MM-DD)"),
    tickers: str | None = typer.Option(
        None, "--tickers", callback=check_tickers, help="comma-separated tickers"
    ),
    universe_id: str | None = typer.Option(None, "--universe-id", help="a stored universe"),
    top: int = typer.Option(50, "--top", min=1, help="print the best this many"),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """Each name's score from 0 (worst) to 100 (best) on a day, best first."""
    from stonks.app.ranking import RankingScoresRequest
    from stonks.cli import _parse_tickers

    body = {
        "universe": _parse_tickers(tickers) or None,
        "universe_id": universe_id,
        "as_of": require_day(as_of, "--as-of"),
    }
    request = call(lambda: RankingScoresRequest.model_validate(body))
    with _service() as (context, service):
        view = call(lambda: service.scores(cli_principal(context, user), ranking_id, request))
    if as_json:
        print_json(view)
        return
    table = Table(title=f"{ranking_id} on {view.as_of}: {len(view.names)} names scored")
    for col in ("rank", "ticker", "score", "factors missing"):
        table.add_column(col)
    for n in view.names[:top]:
        table.add_row(str(n.rank), n.ticker, f"{n.score:.1f}", str(n.missing_factors))
    console.print(table)
    if view.unscored:
        console.print(f"no value for any factor: {', '.join(view.unscored)}")


@app.command("explain")
def explain(
    ranking_id: str = typer.Argument(...),
    ticker: str = typer.Argument(..., help="the name to open"),
    as_of: str = typer.Option(..., "--as-of", help="score on this day (YYYY-MM-DD)"),
    tickers: str | None = typer.Option(
        None, "--tickers", callback=check_tickers, help="comma-separated tickers"
    ),
    universe_id: str | None = typer.Option(None, "--universe-id", help="a stored universe"),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """Why one name has its score: each factor's value, rank, weight, evidence
    grade and filing date, and its part of the score."""
    from stonks.app.ranking import RankingExplainRequest
    from stonks.cli import _parse_tickers

    body = {
        "ticker": ticker,
        "universe": _parse_tickers(tickers) or None,
        "universe_id": universe_id,
        "as_of": require_day(as_of, "--as-of"),
    }
    request = call(lambda: RankingExplainRequest.model_validate(body))
    with _service() as (context, service):
        view = call(lambda: service.explain(cli_principal(context, user), ranking_id, request))
    if as_json:
        print_json(view)
        return
    if view.score is None:
        console.print(f"{view.ticker} on {view.as_of}: no score, no factor has a value for it")
    else:
        console.print(
            f"{view.ticker} on {view.as_of}: score {view.score:.1f}, "
            f"place {view.rank} of {view.ranked}, average rank {view.average:.1f}"
        )
    table = Table(title="what the score is made of")
    for col in ("factor", "group", "value", "place", "rank", "share", "part", "grade", "filed"):
        table.add_column(col)
    for p in view.parts:
        table.add_row(
            p.factor + (" (whole universe)" if p.whole_universe else ""),
            " / ".join(p.groups) or "-",
            "none" if p.value is None else f"{p.value:.4g} {p.currency or ''}".strip(),
            f"{p.place or '-'} of {p.ranked}",
            f"{p.rank:.1f}",
            f"{p.share:.0%}",
            f"{p.score_part:.1f}",
            (p.grade or "-").replace("_", " "),
            "-" if p.filing_date is None else p.filing_date.isoformat(),
        )
    console.print(table)


def rank_gap(
    factor: str = typer.Argument(
        ..., help="a library factor id, a formula or a ranking system (rks_...)"
    ),
    start: str = typer.Option(..., "--start", help="YYYY-MM-DD"),
    end: str = typer.Option(..., "--end", help="YYYY-MM-DD"),
    tickers: str | None = typer.Option(
        None, "--tickers", callback=check_tickers, help="comma-separated tickers"
    ),
    universe_id: str | None = typer.Option(None, "--universe-id", help="a stored universe"),
    top_pct: float = typer.Option(0.2, "--top-pct", help="buy names in this top fraction"),
    sell_pct: float = typer.Option(
        0.4, "--sell-pct", help="sell a held name once it falls out of this top fraction"
    ),
    cost_bps: float = typer.Option(10.0, "--cost-bps", help="cost per unit of turnover"),
    no_record: bool = typer.Option(
        False, "--no-record", help="do not count the two runs in the trial ledger"
    ),
    user: str | None = _USER,
) -> None:
    """Trade a factor monthly with a separate sell rank and without one, and
    show turnover, cost and return for each (REQ-LEAD-RANK-12). Both runs
    count as trials of the factor strategy."""
    from stonks.app.factors import FactorService, RankGapRequest
    from stonks.cli import _parse_tickers

    body = {
        "factor": call(lambda: own_rankings(factor, user)),
        "start": require_day(start, "--start"),
        "end": require_day(end, "--end"),
        "universe": _parse_tickers(tickers) or None,
        "universe_id": universe_id,
        "top_pct": top_pct,
        "sell_pct": sell_pct,
        "cost_bps": cost_bps,
        "record": not no_record,
    }
    request = call(lambda: RankGapRequest.model_validate(body))
    service = cli_common.service(FactorService, migrate_state=False)[1]
    result, run_id = call(lambda: service.rank_gap(request))
    table = Table(
        title=f"{factor}: {result.window[0]} to {result.window[1]}, {result.n_tickers} names, "
        f"{result.cost_bps:g} bps a unit of turnover"
    )
    for col in ("", "buy rank", "sell rank", "names", "turnover", "cost", "return", "before cost"):
        table.add_column(col)
    for label, r in (("without the gap", result.without_gap), ("with the gap", result.with_gap)):
        table.add_row(
            label,
            f"top {r.buy_pct:.0%}",
            f"top {r.sell_pct:.0%}",
            f"{r.mean_names:.1f}",
            f"{r.turnover:.2f}",
            f"{r.cost:.2%}",
            f"{r.total_return:+.2%}",
            f"{r.gross_return:+.2%}",
        )
    console.print(table)
    if run_id:
        console.print(f"trial ledger: run {run_id}, both ways counted as trials")
