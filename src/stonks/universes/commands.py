"""``stonks universe ...``: stored universes from the terminal (roadmap 10.5).

``app`` is a Typer app that the main CLI mounts as ``stonks universe``.
Every command opens the lake itself, like the other CLI commands, so none
of them may run while ``stonks serve`` holds the lake: use the API or the
console then (``/api/universes``).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, cast

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks.cli_common import (
    JSON_FLAG,
    ExitCode,
    audit_shell,
    check_tickers,
    console,
    err_console,
    json_object,
    print_json,
)
from stonks.cli_forward import through_app
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.core.interval import Interval
from stonks.ingest.sources.registry import (
    DEFAULT_SOURCE_ID,
    SOURCE_IDS,
    SourceConfigError,
    build_source,
)

app = typer.Typer(help="Stored universes and on-demand data", no_args_is_help=True)

_KINDS = ("list", "exchange", "rule", "index")
_CSV = typer.Option(
    None, "--csv", help="list only: CSV with a ticker column and optional start/end dates"
)
_HISTORY = typer.Argument(..., help="CSV (date,ticker,action) or JSON history")


def _settings() -> Any:
    from stonks.cli import _settings as cli_settings

    return cli_settings()


def _lake(settings: Any) -> Any:
    from stonks.store.lake import DuckDBLake

    lake = DuckDBLake(settings.lake.path)
    lake.migrate()
    return lake


def _date(value: str | None, flag: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise typer.BadParameter(f"{flag} must be YYYY-MM-DD, got {value!r}") from None


def _fail(message: str) -> None:
    err_console.print(f"[red]{message}[/red]")
    raise typer.Exit(code=1)


def ensure_source(settings: Any, source_id: str) -> Any:
    """The data source an ensure fetches from (``--source``)."""
    if source_id not in SOURCE_IDS:
        raise typer.BadParameter(f"--source must be one of {list(SOURCE_IDS)}, got {source_id!r}")
    try:
        return build_source(source_id, settings.sources)
    except SourceConfigError as exc:
        raise typer.BadParameter(str(exc)) from None


def _print_ensure(report: Any) -> None:
    console.print(
        f"{report.tickers_requested} requested, {report.tickers_up_to_date} up to date, "
        f"{report.tickers_fetched} fetched, {report.tickers_failed} failed "
        f"({report.start} to {report.end}, {report.interval}, {report.source})"
    )
    for warning in report.warnings:
        console.print(f"[yellow]warning[/yellow] {warning}")
    if report.failed:
        console.print(f"[yellow]failed[/yellow] {', '.join(report.failed)}")


def _spec_body(
    kind: str, tickers: str | None, csv: Path | None, spec: str | None
) -> dict[str, Any]:
    """The spec from ``--spec``, ``--tickers`` or ``--csv`` (the last two
    for list universes)."""
    from stonks.universes.imports import MAX_LIST_CSV_CHARS, read_import_file
    from stonks.universes.providers.static_list import parse_list_csv

    if kind not in _KINDS:
        raise typer.BadParameter(f"--kind must be one of {list(_KINDS)}, got {kind!r}")
    if (tickers or csv) and kind != "list":
        raise typer.BadParameter("--tickers and --csv are for list universes")
    try:
        body: Any = json.loads(spec) if spec else {}
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"--spec is not JSON: {exc}") from None
    if not isinstance(body, dict):
        raise typer.BadParameter("--spec must be a JSON object")
    try:
        if csv is not None:
            body = parse_list_csv(read_import_file(csv, limit=MAX_LIST_CSV_CHARS))
        elif tickers:
            body["tickers"] = [t.strip() for t in tickers.split(",") if t.strip()]
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    return body


def _definition(
    universe_id: str,
    kind: str,
    tickers: str | None,
    csv: Path | None,
    spec: str | None,
    name: str | None,
    description: str | None,
    *,
    current: dict[str, Any] | None = None,
) -> Any:
    """A validated definition. ``current`` is the stored spec an update
    keeps when no new one is given."""
    from stonks.universes import UniverseDefinition, UniverseKind

    body = _spec_body(kind, tickers, csv, spec)
    if current is not None and not (tickers or csv or spec):
        body = current
    try:
        definition = UniverseDefinition(
            id=universe_id,
            kind=cast(UniverseKind, kind),  # checked by _spec_body
            name=name,
            description=description,
            spec=body,
        )
        definition.validated()
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    return definition


@app.command("list")
def list_universes(as_json: bool = JSON_FLAG) -> None:
    """Every stored universe with its kind, member count and last refresh."""
    from stonks.universes import UniverseStore

    settings = _settings()
    with _lake(settings) as lake:
        definitions = UniverseStore(lake).list()
    if as_json:
        print_json(definitions)
        return
    table = Table(title=f"{len(definitions)} universes")
    for col in ("id", "kind", "name", "members", "refreshed"):
        table.add_column(col)
    for d in definitions:
        table.add_row(
            d.id,
            d.kind,
            d.name or "",
            "-" if d.member_count is None else str(d.member_count),
            "never" if d.refreshed_at is None else d.refreshed_at.isoformat(timespec="minutes"),
        )
    console.print(table)


@app.command("show")
def show(
    universe_id: str = typer.Argument(..., help="universe id"),
    as_json: bool = JSON_FLAG,
) -> None:
    """A universe's definition, always as JSON."""
    from stonks.universes import UniverseStore

    settings = _settings()
    with _lake(settings) as lake:
        try:
            definition = UniverseStore(lake).get(universe_id)
        except KeyError:
            _fail(f"no universe {universe_id!r}")
    print_json(definition)


@app.command("create")
@through_app(app_writes.universe_create)
def create(
    universe_id: str = typer.Argument(..., help="new universe id (lowercase, digits, _ . -)"),
    kind: str = typer.Option("list", "--kind", help="|".join(_KINDS)),
    tickers: str | None = typer.Option(
        None, "--tickers", callback=check_tickers, help="list only: comma-separated tickers"
    ),
    csv: Path | None = _CSV,
    spec: str | None = typer.Option(
        None,
        "--spec",
        callback=json_object,
        help="kind settings as a JSON object (see docs/universes.md)",
    ),
    name: str | None = typer.Option(None, "--name"),
    description: str | None = typer.Option(None, "--description"),
) -> None:
    """Store a universe definition. It has no members until its first refresh."""
    from stonks.universes import UniverseStore

    definition = _definition(universe_id, kind, tickers, csv, spec, name, description)
    settings = _settings()
    with _lake(settings) as lake:
        store = UniverseStore(lake)
        if store.exists(universe_id):
            _fail(f"universe {universe_id!r} already exists")
        store.save(definition)
    _claim_for_shell(settings, universe_id)
    console.print(f"[green]created {universe_id}[/green] ({kind}); refresh it to add members")


def _claim_for_shell(settings: Any, universe_id: str) -> None:
    """The shell's admin owns a universe the shell makes, shared with
    everyone as shell-made universes always were."""
    from stonks.app.universe_access import UniverseAccess
    from stonks.cli_common import shell_context, shell_principal

    UniverseAccess(shell_context(settings=settings)).claim(
        shell_principal(), universe_id, shared=True
    )


@app.command("update")
@through_app(app_writes.universe_update)
def update(
    universe_id: str = typer.Argument(..., help="universe id"),
    kind: str | None = typer.Option(None, "--kind", help="|".join(_KINDS) + " (default: as is)"),
    tickers: str | None = typer.Option(
        None, "--tickers", callback=check_tickers, help="list only: comma-separated tickers"
    ),
    csv: Path | None = _CSV,
    spec: str | None = typer.Option(
        None, "--spec", callback=json_object, help="new kind settings as a JSON object"
    ),
    name: str | None = typer.Option(None, "--name"),
    description: str | None = typer.Option(None, "--description"),
) -> None:
    """Change a definition. What you leave out stays. The members stay as
    they are until the next refresh."""
    from stonks.universes import UniverseStore

    settings = _settings()
    with _lake(settings) as lake:
        store = UniverseStore(lake)
        try:
            current = store.get(universe_id)
        except KeyError:
            _fail(f"no universe {universe_id!r}")
            return
        new_kind = kind or current.kind
        keep = current.spec if new_kind == current.kind else {}
        definition = _definition(
            universe_id,
            new_kind,
            tickers,
            csv,
            spec,
            current.name if name is None else name,
            current.description if description is None else description,
            current=keep,
        )
        store.save(definition)
    console.print(f"[green]updated {universe_id}[/green]; refresh it to rebuild the members")


@app.command("history")
def history(
    universe_id: str = typer.Argument(..., help="universe id"),
    ticker: str | None = typer.Option(None, "--ticker", help="tickers containing this"),
    limit: int = typer.Option(100, "--limit", min=1, help="rows to show"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Membership spans, latest change first: who joined and left, when."""
    from stonks.universes import UniverseStore
    from stonks.universes.base import EARLIEST

    settings = _settings()
    with _lake(settings) as lake:
        store = UniverseStore(lake)
        if not store.exists(universe_id):
            _fail(f"no universe {universe_id!r}")
        spans, total = store.membership_history(universe_id, ticker=ticker, limit=limit)
    if as_json:
        print_json({"total": total, "spans": spans})
        return
    table = Table(title=f"{universe_id}: {total} spans")
    for col in ("ticker", "joined", "left"):
        table.add_column(col)
    for s in spans:
        joined = "from the start" if s.start_date <= EARLIEST else s.start_date.isoformat()
        table.add_row(s.ticker, joined, "" if s.end_date is None else s.end_date.isoformat())
    console.print(table)


@app.command("delete")
@through_app(app_writes.universe_delete)
def delete(
    universe_id: str = typer.Argument(..., help="universe id"),
    yes: bool = typer.Option(False, "--yes", help="confirm the delete"),
) -> None:
    """Delete a definition and its membership rows. Refused while the daily
    trading run, a strategy, a rule universe or a screen alert uses it."""
    from stonks.store.state import SqliteState
    from stonks.universes import UniverseStore
    from stonks.universes.usage import describe_uses, universe_uses

    if not yes:
        raise typer.BadParameter(
            f"deleting {universe_id!r} removes it and its members for good: add --yes"
        )
    settings = _settings()
    with _lake(settings) as lake:
        store = UniverseStore(lake)
        if not store.exists(universe_id):
            _fail(f"no universe {universe_id!r}")
        with SqliteState(settings.state.path) as state:
            state.migrate()
            uses = universe_uses(universe_id, lake=lake, state=state, settings=settings)
        if uses:
            _fail(f"universe {universe_id!r} is in use by: {', '.join(describe_uses(uses))}")
        store.delete(universe_id)
    console.print(f"deleted {universe_id}")


@app.command("refresh")
@through_app(app_writes.universe_refresh)
def refresh(
    universe_id: str = typer.Argument(..., help="universe id"),
    as_of: str | None = typer.Option(None, "--as-of", help="refresh date (default today)"),
) -> None:
    """Rebuild the universe's point-in-time membership from its definition."""
    from stonks.universes import UniverseStore, refresh_universe
    from stonks.universes.membership_audit import membership_details

    day = _date(as_of, "--as-of")
    settings = _settings()
    with _lake(settings) as lake:
        if not UniverseStore(lake).exists(universe_id):
            _fail(f"no universe {universe_id!r}")
        try:
            result = refresh_universe(
                lake,
                universe_id,
                as_of=day,
                source_factory=lambda sid: ensure_source(settings, sid or DEFAULT_SOURCE_ID),
            )
        except ValueError as exc:
            _fail(str(exc))
    audit_shell(
        settings.state.path,
        "universe.refreshed",
        "universe",
        universe_id,
        membership_details(
            result.diff,
            extra={"members": result.members, "current_members": result.current_members},
        ),
    )
    console.print(
        f"{universe_id}: {result.members} members, {result.current_members} current, "
        f"{result.spans} spans"
    )
    for warning in result.warnings:
        console.print(f"[yellow]warning[/yellow] {warning}")


@app.command("listed")
def listed(
    exchange: str | None = typer.Argument(None, help="venue (NYSE) or exchange code (US)"),
    as_of: str = typer.Option(..., "--as-of", help="YYYY-MM-DD, the day to answer for"),
    as_json: bool = JSON_FLAG,
) -> None:
    """What was listed on one past day, names delisted since included."""
    from stonks.store.listings import listed_on

    day = _date(as_of, "--as-of")
    assert day is not None  # the option is required
    with _lake(_settings()) as lake:
        frame, total = listed_on(lake, day, exchange=exchange)
    if as_json:
        print_json({"day": day, "total": total, "instruments": frame.to_dict(orient="records")})
        return
    for row in frame.to_dict(orient="records"):
        since = row["listed_from"] or "unknown"
        until = f" until {row['listed_until']}" if row["listed_until"] else ""
        typer.echo(f"{row['id']}\t{since}{until}")
    typer.echo(f"{total} listed on {day}", err=True)


@app.command("members")
def members(
    universe_id: str = typer.Argument(..., help="universe id"),
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD (default today)"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Members on one day, one per line. The count and the date go to
    stderr; without --as-of the date is today's in UTC, and it says so
    (REQ-UNIV-SET-14)."""
    asked = _date(as_of, "--as-of")
    day = asked or today(SYSTEM_CLOCK)
    settings = _settings()
    with _lake(settings) as lake:
        if universe_id not in lake.universe_ids():
            _fail(f"universe {universe_id!r} has no members: create and refresh it first")
        tickers = lake.members_as_of(universe_id, day)
    if as_json:
        print_json(tickers)
        return
    for ticker in tickers:
        console.print(ticker)
    label = f"{day} (today in UTC)" if asked is None else str(day)
    typer.echo(f"{len(tickers)} members on {label}", err=True)


@app.command("coverage")
def coverage(
    universe_id: str = typer.Argument(..., help="universe id"), as_json: bool = JSON_FLAG
) -> None:
    """Members per year (on 30 June) against today's count, with a warning
    when the history thins out going back (REQ-UNIV-SET-20)."""
    from stonks.app.universes import coverage_days, coverage_of
    from stonks.universes import UniverseStore

    with _lake(_settings()) as lake:
        store = UniverseStore(lake)
        if not store.exists(universe_id):
            _fail(f"no universe {universe_id!r}")
        days = coverage_days(store.first_dated_change(universe_id), today(SYSTEM_CLOCK))
        report = coverage_of(universe_id, store.members_on_days(universe_id, days))
    if as_json:
        print_json(report.model_dump(mode="json"))
        return
    table = Table(title=f"{universe_id}: members per year against {report.expected or 0} today")
    for col in ("year", "on", "members", "share"):
        table.add_column(col)
    for y in report.years:
        share = "" if y.share is None else f"{y.share:.0%}"
        table.add_row(
            str(y.year), y.as_of.isoformat(), str(y.members), share + (" thin" if y.thin else "")
        )
    console.print(table)
    if report.warning:
        console.print(f"[yellow]{report.warning}[/yellow]")


@app.command("ensure")
@through_app(app_writes.universe_ensure)
def ensure(
    universe_id: str = typer.Argument(..., help="universe id"),
    start: str = typer.Option(..., "--start", help="YYYY-MM-DD"),
    end: str = typer.Option(..., "--end", help="YYYY-MM-DD"),
    interval: str = typer.Option("1d", "--interval", help="bar interval (1d, 1h, 5m, ...)"),
    source: str = typer.Option(DEFAULT_SOURCE_ID, "--source", help="|".join(SOURCE_IDS)),
) -> None:
    """Fetch the missing bars of every member over the window, delisted
    names included. Only the gaps are fetched (\\[ensure] settings)."""
    from stonks.app.lab import build_data_ensurer

    start_d, end_d = _date(start, "--start"), _date(end, "--end")
    assert start_d is not None and end_d is not None
    if start_d > end_d:
        raise typer.BadParameter("--start must be on or before --end")
    try:
        bar_interval = Interval.parse(interval)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--interval") from None
    settings = _settings()
    data_source = ensure_source(settings, source)
    with _lake(settings) as lake:
        if universe_id not in lake.universe_ids():
            _fail(f"universe {universe_id!r} has no members: create and refresh it first")
        tickers = lake.members_between(universe_id, start_d, end_d)
        report = build_data_ensurer(settings, lake, data_source).ensure(
            tickers, start_d, end_d, bar_interval
        )
    _print_ensure(report)
    if report.all_failed:
        raise typer.Exit(ExitCode.FAILED)


@app.command("delete-index-day")
@through_app(app_writes.universe_delete_index_day)
def delete_index_day(
    index_id: str = typer.Argument(..., help="index id, e.g. sp500"),
    day: str = typer.Argument(..., help="the day to remove, YYYY-MM-DD"),
    reason: str = typer.Option(..., "--reason", help="why; kept in the audit log"),
) -> None:
    """Remove the snapshot and the changes an index history holds for one
    day, such as a wrong import."""
    from stonks.universes import UniverseStore
    from stonks.universes.membership_audit import MemberDiff, membership_details

    when = _date(day, "DAY")
    if when is None or len(reason.strip()) < 3:
        raise typer.BadParameter("give the day and a reason of at least 3 characters")
    settings = _settings()
    with _lake(settings) as lake:
        store = UniverseStore(lake)
        before = store.index_history(index_id)
        gone = store.delete_index_day(index_id, when)
        after = store.index_history(index_id)
    if not gone:
        _fail(f"no history of the index {index_id!r} on {when.isoformat()}")
    diff = MemberDiff.between(
        before.constituents if before else (), after.constituents if after else ()
    )
    audit_shell(
        settings.state.path,
        "universe.index_day_deleted",
        "universe",
        index_id,
        membership_details(
            diff, reason=reason.strip(), extra={"day": when.isoformat(), "rows": gone}
        ),
    )
    latest = after.as_of.isoformat() if after and after.as_of else "none"
    console.print(f"{index_id}: removed {when.isoformat()}; latest snapshot now {latest}")


@app.command("import-index")
@through_app(app_writes.universe_import_index)
def import_index(
    index_id: str = typer.Argument(..., help="index id, e.g. sp500"),
    path: Path = _HISTORY,
    fmt: str | None = typer.Option(None, "--format", help="csv|json (default: file extension)"),
) -> None:
    """Import an index's constituents and changes for index universes."""
    from stonks.universes import UniverseStore
    from stonks.universes.imports import MAX_INDEX_HISTORY_CHARS, read_import_file
    from stonks.universes.index_import import parse_index_history
    from stonks.universes.membership_audit import membership_details

    kind = fmt or ("json" if path.suffix.lower() == ".json" else "csv")
    if kind not in ("csv", "json"):
        raise typer.BadParameter("--format must be csv or json")
    try:
        content = read_import_file(path, limit=MAX_INDEX_HISTORY_CHARS)
        history = parse_index_history(content, kind, index_id=index_id, today=today(SYSTEM_CLOCK))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    settings = _settings()
    with _lake(settings) as lake:
        diff = UniverseStore(lake).save_index_history(history)
    audit_shell(
        settings.state.path,
        "universe.index_imported",
        "universe",
        index_id,
        membership_details(
            diff,
            extra={"constituents": len(history.constituents), "changes": len(history.changes)},
        ),
    )
    console.print(
        f"{index_id}: {len(history.constituents)} constituents, {len(history.changes)} changes"
    )
