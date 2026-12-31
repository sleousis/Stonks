"""``stonks screener``: run screens, keep saved ones and store a screen as a
universe (roadmap 20.8). Mounted by :mod:`stonks.cli`.

Commands act as the owner unless ``--user`` names someone. They open the
lake, so while ``stonks serve`` runs, use the API, the console or MCP."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_calendars import call, cli_principal
from stonks.cli_common import JSON_FLAG, console, parse_day, print_json
from stonks.cli_forward import through_app

app = typer.Typer(help="Stock screener and saved screens", no_args_is_help=True)

_USER = typer.Option(None, "--user", help="act as this user (email or id); default: the owner")
_SPEC = typer.Option(
    None, "--spec", help='screen as JSON, e.g. {"filters": [{"metric": "pe_ratio", "max": 15}]}'
)
_SCREEN = typer.Option(None, "--screen", help="one of your saved screens by id")


def _spec(value: str | None) -> dict[str, Any] | None:
    if value is None:
        return None
    try:
        body = json.loads(value)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"not JSON: {exc}", param_hint="--spec") from None
    if not isinstance(body, dict):
        raise typer.BadParameter("must be a JSON object", param_hint="--spec")
    return body


@contextmanager
def _service() -> Iterator[tuple[Any, Any, Any]]:
    from stonks.app.jobs import JobRunner, JobStore
    from stonks.app.screener import ScreenerService
    from stonks.app.universes import UniverseService

    context = cli_common.shell_context(migrate_lake=True)
    runner = JobRunner(JobStore(context.settings.state.path), max_workers=1)
    try:
        universes = UniverseService(context, runner)
        yield context, ScreenerService(context, universes), universes
    finally:
        runner.shutdown()


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.4g}"


@app.command("metrics")
def metrics(as_json: bool = JSON_FLAG) -> None:
    """Every metric a screen may filter or sort on."""
    from stonks.app.screener import ScreenerService

    if as_json:
        print_json(ScreenerService.metrics())
        return
    table = Table(title="screen metrics")
    for col in ("id", "group", "unit", "description"):
        table.add_column(col)
    for m in ScreenerService.metrics():
        table.add_row(m.id, m.group, m.unit, m.description)
    console.print(table)


@app.command("presets")
def presets(as_json: bool = JSON_FLAG) -> None:
    """Named starting screens. Pass a spec to run or save with --spec."""
    from stonks.app.screener import ScreenerService

    found = ScreenerService.presets()
    if as_json:
        print_json([p.model_dump(mode="json", exclude_none=True) for p in found])
        return
    table = Table(title="preset screens")
    for col in ("id", "name", "what it looks for"):
        table.add_column(col)
    for p in found:
        table.add_row(p.id, p.name, p.description)
    console.print(table)


@app.command("run")
def run(
    spec: str | None = _SPEC,
    screen: str | None = _SCREEN,
    as_of: str | None = typer.Option(None, "--as-of", help="screen on this day (default today)"),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """Run a screen and print the matches with their metric values."""
    from stonks.app.screener import ScreenRunRequest

    body = {"spec": _spec(spec), "screen_id": screen, "as_of": parse_day(as_of, "--as-of")}
    request = call(lambda: ScreenRunRequest.model_validate(body))
    with _service() as (context, service, _):
        result = call(lambda: service.run(cli_principal(context, user), request))
    if as_json:
        print_json(result)
        return
    table = Table(
        title=f"{result.matched} of {result.candidates} candidates on {result.as_of}"
        + (" (cut to the limit)" if result.truncated else "")
    )
    for col in ("ticker", "name", "sector", *result.metrics):
        table.add_column(col)
    for row in result.rows:
        table.add_row(
            row.ticker,
            row.name or "",
            row.sector or "",
            *(_fmt(row.values.get(m)) for m in result.metrics),
        )
    console.print(table)


@app.command("list")
def list_screens(user: str | None = _USER, as_json: bool = JSON_FLAG) -> None:
    """Your saved screens."""
    with _service() as (context, service, _):
        screens = call(lambda: service.list(cli_principal(context, user)))
    if as_json:
        print_json(screens)
        return
    if not screens:
        console.print("no saved screens")
        return
    table = Table(title="saved screens")
    for col in ("id", "name", "spec"):
        table.add_column(col)
    for s in screens:
        table.add_row(s.id, s.name, json.dumps(s.spec.model_dump(exclude_defaults=True)))
    console.print(table)


@app.command("save")
@through_app(app_writes.screener_save)
def save(
    name: str = typer.Argument(..., help="a name, unique among your screens"),
    spec: str = typer.Option(..., "--spec", help="screen as JSON"),
    user: str | None = _USER,
) -> None:
    """Save a screen under a name."""
    from stonks.app.screener import SavedScreenCreate

    body = call(lambda: SavedScreenCreate.model_validate({"name": name, "spec": _spec(spec)}))
    with _service() as (context, service, _):
        saved = call(lambda: service.create(cli_principal(context, user), body))
    console.print(f"saved {saved.id} ({saved.name})")


@app.command("delete")
@through_app(app_writes.screener_delete)
def delete(screen_id: str = typer.Argument(...), user: str | None = _USER) -> None:
    """Delete one of your saved screens."""
    with _service() as (context, service, _):
        call(lambda: service.delete(cli_principal(context, user), screen_id))
    console.print(f"deleted {screen_id}")


@app.command("universe")
@through_app(app_writes.screener_universe)
def universe(
    universe_id: str = typer.Argument(..., help="new universe id (lowercase, digits, _ . -)"),
    spec: str | None = _SPEC,
    screen: str | None = _SCREEN,
    mode: str = typer.Option("rule", "--mode", help="rule (point in time) | snapshot"),
    start: str | None = typer.Option(None, "--start", help="rule: first rebalance date"),
    end: str | None = typer.Option(None, "--end", help="rule: last date (default open)"),
    rebalance: str = typer.Option("monthly", "--rebalance", help="weekly | monthly | quarterly"),
    name: str | None = typer.Option(None, "--name"),
    refresh: bool = typer.Option(True, "--refresh/--no-refresh", help="fill the members now"),
    user: str | None = _USER,
) -> None:
    """Store a screen as a universe for the lab, then fill its members."""
    from stonks.app.screener import ScreenUniverseRequest

    body = {
        "universe_id": universe_id,
        "spec": _spec(spec),
        "screen_id": screen,
        "mode": mode,
        "start": parse_day(start, "--start"),
        "end": parse_day(end, "--end"),
        "rebalance": rebalance,
        "name": name,
        "refresh": False,
    }
    request = call(lambda: ScreenUniverseRequest.model_validate(body))
    with _service() as (context, service, universes):
        view = call(lambda: service.to_universe(cli_principal(context, user), request))
        for warning in view.warnings:
            console.print(f"[yellow]warning[/yellow]: {warning}")
        console.print(f"stored {view.universe.kind} universe {view.universe.id}")
        if refresh:
            done = call(lambda: universes.refresh(universe_id))
            console.print(f"{done.members} members, {done.current_members} today")


# ---- screen alerts (roadmap 23.17) ------------------------------------------------------

_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _alerts() -> tuple[Any, Any]:
    from stonks.app.screen_alerts import ScreenAlertService

    return cli_common.service(ScreenAlertService)


def _weekday(value: str | None) -> int | None:
    if value is None:
        return None
    day = value.strip().lower()[:3]
    if day not in _WEEKDAYS:
        raise typer.BadParameter("a day like mon, tue ... sun", param_hint="--weekly")
    return _WEEKDAYS.index(day)


@app.command("alert")
def alert(
    screen_id: str = typer.Argument(..., help="one of your saved screens"),
    weekly: str | None = typer.Option(None, "--weekly", help="run weekly on this day (mon..sun)"),
    off: bool = typer.Option(False, "--off", help="keep the alert but switch it off"),
    dropped: bool | None = typer.Option(
        None, "--dropped/--no-dropped", help="also alert about names that drop out of the screen"
    ),
    user: str | None = _USER,
) -> None:
    """Alert on a saved screen: daily (default) or weekly, notify only."""
    from stonks.app.screen_alerts import ScreenAlertSet

    day = _weekday(weekly)
    body = call(
        lambda: ScreenAlertSet(
            enabled=not off,
            cadence="weekly" if day is not None else "daily",
            weekday=day,
            notify_dropped=dropped,
        )
    )
    context, service = _alerts()
    view = call(lambda: service.set(cli_principal(context, user), screen_id, body))
    when = f"weekly on {_WEEKDAYS[view.weekday]}" if view.weekday is not None else "daily"
    state = "on" if view.enabled else "off"
    also = ", drop-outs too" if view.notify_dropped else ""
    console.print(f"alert on {view.screen_name} ({view.screen_id}): {when}, {state}{also}")


@app.command("alert-delete")
def alert_delete(screen_id: str = typer.Argument(...), user: str | None = _USER) -> None:
    """Remove the alert from a saved screen (the screen stays)."""
    context, service = _alerts()
    call(lambda: service.delete(cli_principal(context, user), screen_id))
    console.print(f"removed the alert on {screen_id}")


@app.command("alerts")
def alerts(user: str | None = _USER, as_json: bool = JSON_FLAG) -> None:
    """Your screen alerts."""
    context, service = _alerts()
    rows = call(lambda: service.list(cli_principal(context, user)))
    if as_json:
        print_json(rows)
        return
    if not rows:
        console.print("no screen alerts")
        return
    table = Table(title="screen alerts")
    for col in ("screen", "name", "when", "on", "last run", "matched", "error"):
        table.add_column(col)
    for a in rows:
        when = f"weekly {_WEEKDAYS[a.weekday]}" if a.weekday is not None else "daily"
        table.add_row(
            a.screen_id,
            a.screen_name,
            when,
            "yes" if a.enabled else "no",
            str(a.last_as_of or "-"),
            str(a.matched),
            a.last_error or "",
        )
    console.print(table)


@app.command("alert-events")
def alert_events(
    screen: str | None = _SCREEN,
    limit: int = typer.Option(20, "--limit", min=1, max=500),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """When your screens found new names, newest first."""
    context, service = _alerts()
    page = call(
        lambda: service.events(
            cli_principal(context, user), screen_id=screen, limit=limit, offset=0
        )
    )
    if as_json:
        print_json(page)
        return
    if not page.items:
        console.print("no screen alert events")
        return
    table = Table(title=f"screen alert events ({page.total})")
    for col in ("day", "screen", "new names", "dropped out", "matched"):
        table.add_column(col)
    for e in page.items:
        table.add_row(
            str(e.as_of),
            e.screen_name or e.screen_id,
            ", ".join(e.tickers),
            ", ".join(e.dropped),
            str(e.matched),
        )
    console.print(table)


@app.command("alerts-run")
@through_app(app_writes.screener_alerts_run)
def alerts_run(
    as_of: str | None = typer.Option(None, "--as-of", help="run on this day (default today)"),
) -> None:
    """Run every due screen alert of every person now (the scheduler's
    screen_alerts job). Opens the lake."""
    _, service = _alerts()
    out = service.evaluate(as_of=parse_day(as_of, "--as-of"))
    console.print(
        f"{out.ran} of {out.alerts} alerts ran: {out.baselines} baselines, {out.fired} found"
        f" new names, {out.published} sent, {out.failed} failed"
    )
