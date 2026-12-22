"""``stonks ops``: restart the running app without losing work
(docs/deploy.md "Restart and stop"), and list what needs the owner while
they are away (``stonks ops away``, REQ-OPS-ABS-7). Mounted by
:mod:`stonks.cli`.

The command asks the app to prepare for restart, exactly like the console's
Restart button: nothing is killed, and work that cannot finish before the
deadline defers the restart. Force is in the console only, on purpose: a
script must never stop running work (REQ-OPS-CD-55, CD-56)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import typer

from stonks.cli_common import JSON_FLAG, ExitCode, app_client, ask_app, print_json

app = typer.Typer(
    help="Restart the running app without losing work, and plan an absence",
    no_args_is_help=True,
)

_DRAIN = "/api/ops/drain"
_POLL_SECONDS = 2.0
#: How long the launcher and the startup checks may take.
_COME_BACK_SECONDS = 600.0

_REASON = typer.Option(..., "--reason", help="why, kept in the audit log")
_DEADLINE = typer.Option(
    None,
    "--deadline",
    min=1,
    max=120,
    help="minutes running work may take before the restart is deferred "
    "(default \\[deploy] drain_max_minutes, 10)",
)
_CHECKPOINT = typer.Option(
    False,
    "--checkpoint-jobs",
    help="lab runs stop after their current trial and continue after the restart, "
    "instead of being waited for",
)
_OVERRIDE = typer.Option(
    None,
    "--override-reason",
    help="go on although approved tickets are in their submit window, a trading run is due "
    "or the intraday engine runs. Kept in the audit log, and needs an admin's token",
)
_SERVER = typer.Option(
    None,
    "--server",
    help="the running app's URL (default STONKS_API_URL, \\[scheduler].api_url "
    "or \\[mcp].api_url); uses STONKS_CLI_TOKEN",
)

# replaced in tests
_connect: Callable[[str, str], Any] | None = None
_sleep = time.sleep


def _busy(view: dict[str, Any]) -> str:
    waiting = [i["label"] for i in view.get("items", []) if i["state"] == "busy"]
    return ", ".join(waiting) or "nothing"


def _why(view: dict[str, Any]) -> str:
    return "; ".join(b["label"] for b in view.get("blockers", [])) or f"busy: {_busy(view)}"


def _print(view: dict[str, Any]) -> None:
    typer.echo(f"{view['state']} since {view['started_at']}: {view['reason']}")
    for item in view.get("items", []):
        owner = f", {item['owner']}" if item.get("owner") else ""
        typer.echo(f"  {item['state']:<9} {item['label']}{owner}")
    if view["state"] == "draining":
        typer.echo(f"  deadline {view['deadline_at']}")
    for blocker in view.get("blockers", []):
        typer.echo(f"  {blocker['label']}")


@app.command("restart")
def restart(
    reason: str = _REASON,
    deadline: int | None = _DEADLINE,
    checkpoint_jobs: bool = _CHECKPOINT,
    override_reason: str | None = _OVERRIDE,
    server: str | None = _SERVER,
) -> None:
    """Restart the app: running work finishes or parks first, and continues
    after the start. Exits 1 when the restart was deferred or cancelled."""
    client = app_client(server, _connect)
    try:
        view = _start(
            client, reason, deadline, checkpoint_jobs, override_reason, exit_when_drained=True
        )
        _follow(client, view, until="exited")
        typer.echo("the app is back")
        _print_resumed(ask_app(client, "GET", f"{_DRAIN}/resume-report"))
    finally:
        client.close()


@app.command("drain")
def drain(
    reason: str = _REASON,
    deadline: int | None = _DEADLINE,
    checkpoint_jobs: bool = _CHECKPOINT,
    override_reason: str | None = _OVERRIDE,
    server: str | None = _SERVER,
) -> None:
    """Prepare only, for a stop by hand (an upgrade, signing out): returns
    once nothing would be lost. The app stays up, and goes back to work by
    itself when nobody stops it."""
    client = app_client(server, _connect)
    try:
        view = _start(
            client, reason, deadline, checkpoint_jobs, override_reason, exit_when_drained=False
        )
        view = _follow(client, view, until="drained")
        typer.echo(f"drained: stop the app before {view['expires_at']}")
    finally:
        client.close()


def _start(
    client: Any,
    reason: str,
    deadline: int | None,
    checkpoint_jobs: bool,
    override_reason: str | None,
    *,
    exit_when_drained: bool,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "origin": "cli",
        "reason": reason,
        "exit_when_drained": exit_when_drained,
    }
    if deadline is not None:
        body["deadline_s"] = deadline * 60
    if checkpoint_jobs:
        body["long_jobs"] = "checkpoint"
    if override_reason is not None:
        body["override_reason"] = override_reason
    view = ask_app(client, "POST", _DRAIN, body)
    typer.echo(f"preparing for restart, deadline {view['deadline_at']}", err=True)
    return view


def _follow(client: Any, view: dict[str, Any], *, until: str) -> dict[str, Any]:
    """Print what the restart waits for, until the drain is ``until``."""
    from stonks.scheduling.api_client import SchedulerApiError

    drain_id, waiting, away = view["id"], "", 0.0
    while True:
        state = view["state"]
        if state == until or view["id"] != drain_id:
            return view
        if state in ("expired", "cancelled", "refused"):
            why = f"not restarted ({state}): {_why(view)}. Everything goes on as before."
            typer.echo(why, err=True)
            raise typer.Exit(code=ExitCode.FAILED)
        if state == "draining" and _busy(view) != waiting:
            waiting = _busy(view)
            typer.echo(f"waiting for: {waiting}", err=True)
        _sleep(_POLL_SECONDS)
        try:
            view = client.get(_DRAIN) or view
            away = 0.0
        except SchedulerApiError as exc:
            # away, or starting: the launcher brings it back
            if exc.status is not None and exc.status < 500:
                typer.echo(f"the app refused: {exc}", err=True)
                raise typer.Exit(code=ExitCode.USAGE) from exc
            if away == 0.0:
                typer.echo("restarting", err=True)
            away += _POLL_SECONDS
            if away >= _COME_BACK_SECONDS:
                minutes = f"{_COME_BACK_SECONDS / 60:.0f} minutes"
                typer.echo(f"the app did not come back after {minutes}", err=True)
                raise typer.Exit(code=ExitCode.FAILED) from exc


def _print_resumed(report: dict[str, Any] | None) -> None:
    for item in (report or {}).get("items", []):
        why = f" ({item['reason']})" if item.get("reason") else ""
        typer.echo(f"  {item['outcome'].replace('_', ' ')}: {item['label']}{why}")


@app.command("away")
def away(
    start: str = typer.Option(..., "--from", help="the first day away (YYYY-MM-DD)"),
    end: str = typer.Option(..., "--to", help="the last day away (YYYY-MM-DD)"),
    as_json: bool = typer.Option(False, "--json", help="print the list as JSON"),
) -> None:
    """What will need you from --from to --to: the weekly broker login,
    orders waiting for approval, a data plan that ends, and reviews that fall
    due. It only reads."""
    import json
    from datetime import date

    from stonks.cli import _settings
    from stonks.production.away import away_plan
    from stonks.store.state import SqliteState

    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        typer.echo("give the days as YYYY-MM-DD", err=True)
        raise typer.Exit(ExitCode.USAGE) from None
    settings = _settings()
    state = SqliteState(settings.state.path)
    try:
        items = away_plan(state, settings, first, last)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(ExitCode.USAGE) from None
    finally:
        state.close()
    if as_json:
        typer.echo(json.dumps([i.as_dict() for i in items], indent=2))
        return
    if not items:
        typer.echo(f"nothing needs you from {first} to {last}")
        return
    for i in items:
        where = f"  ({i.link})" if i.link else ""
        typer.echo(f"{i.on}  {i.title}: {i.detail}{where}")


@app.command("status")
def status(server: str | None = _SERVER, as_json: bool = JSON_FLAG) -> None:
    """The restart in progress or the last one: what it waits for, holds
    and parked."""
    client = app_client(server, _connect)
    try:
        view = ask_app(client, "GET", _DRAIN)
    finally:
        client.close()
    if as_json:
        print_json(view)
        return
    if view is None:
        typer.echo("no restart yet")
        return
    _print(view)


@app.command("cancel")
def cancel(
    reason: str = typer.Option("cancelled from the shell", "--reason"),
    server: str | None = _SERVER,
) -> None:
    """Call the restart off: held and parked work goes on now."""
    client = app_client(server, _connect)
    try:
        _print(ask_app(client, "POST", f"{_DRAIN}/cancel", {"reason": reason}))
    finally:
        client.close()
