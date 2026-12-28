"""``stonks price-alerts``: a person's price alert rules, and the check the
scheduler runs after each price ingest.

Mounted by :mod:`stonks.cli`. Rules belong to a person, so ``list``,
``create``, ``delete`` and ``events`` name one with ``--user``. ``run``
checks every rule of every person, as the operator."""

from __future__ import annotations

from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_common import JSON_FLAG, call, console, parse_day, print_json
from stonks.cli_forward import through_app

app = typer.Typer(help="Price alerts on tickers and watchlists", no_args_is_help=True)

_USER = typer.Option(..., "--user", help="the person (email or id)")


def _service() -> tuple[Any, Any]:
    from stonks.app.price_alerts import PriceAlertService

    return cli_common.service(PriceAlertService)


def _principal(context: Any, user: str) -> Any:
    """The person as a principal acting from the shell (their role's scopes)."""
    from stonks.accounts import NotFound, UserRepository
    from stonks.auth.principal import ROLE_SCOPES, Principal

    with context.state() as state:
        users = UserRepository(state)
        try:
            found = users.get_by_email(user) if "@" in user else users.get(user)
        except NotFound:
            raise typer.BadParameter(f"no user {user!r}", param_hint="--user") from None
    return Principal.create(
        user_id=found.id,
        kind=found.kind,
        role=found.role,
        scopes=ROLE_SCOPES[found.role],
        mfa_fresh=False,
        via="cli",
    )


def _target(rule: Any) -> str:
    return rule.ticker or f"watchlist {rule.watchlist_id}"


def _threshold(rule: Any) -> str:
    if rule.condition == "moves_pct":
        return f"{rule.pct:g}% in {rule.window_days}d"
    if rule.days_ahead is not None:
        return f"within {rule.days_ahead}d"
    return f"{rule.level:g}"


def _every(rule: Any) -> str:
    return "every" if rule.days_ahead is not None else f"every ({rule.cooldown_hours or 0} h)"


def _fires(rule: Any) -> str:
    out = "once" if rule.trigger_mode == "once" else _every(rule)
    return out + (f", ends {rule.expires_on}" if rule.expires_on else "")


def _print_when(after: int | None) -> None:
    """Alerts read daily closes: say when, so nobody waits for a live one."""
    when = (
        "no scheduled job checks them"
        if after is None
        else (f"checked {after} min after the session close")
    )
    console.print(f"Price alerts read daily closes, not live prices: {when}.")


@app.command("list")
def list_rules(user: str = _USER, as_json: bool = JSON_FLAG) -> None:
    """A person's rules, with the price each last saw."""
    context, service = _service()
    rules = call(lambda: service.list(_principal(context, user)))
    if as_json:
        print_json(rules)
        return
    if not rules:
        console.print("no price alerts")
        return
    table = Table(title="price alerts")
    for col in ("id", "name", "target", "condition", "threshold", "fires", "on", "last seen"):
        table.add_column(col)
    for r in rules:
        seen = ", ".join(f"{t} {v['price']:g} ({v['observed_at']})" for t, v in r.last_seen.items())
        table.add_row(
            r.id,
            r.name or "",
            _target(r),
            r.condition,
            _threshold(r),
            _fires(r),
            "yes" if r.enabled else "no",
            seen or "-",
        )
    console.print(table)
    _print_when(service.check_after())


@app.command("create")
def create(
    condition: str = typer.Option(
        ...,
        "--condition",
        help="crosses_above | crosses_below | moves_pct | earnings_within | ex_dividend_within",
    ),
    ticker: str | None = typer.Option(None, "--ticker", help="one instrument id"),
    watchlist: str | None = typer.Option(None, "--watchlist", help="or one of the watchlist ids"),
    level: float | None = typer.Option(None, "--level", help="the price (crossings)"),
    pct: float | None = typer.Option(None, "--pct", help="percent move (moves_pct)"),
    window_days: int | None = typer.Option(None, "--window-days", help="days (moves_pct)"),
    days_ahead: int | None = typer.Option(
        None, "--days-ahead", help="days before the event (earnings_within, ex_dividend_within)"
    ),
    name: str | None = typer.Option(None, "--name"),
    trigger: str = typer.Option(
        "once", "--trigger", help="once (turns off after it fires) | every (with a cooldown)"
    ),
    cooldown_hours: int | None = typer.Option(
        None, "--cooldown-hours", help="every: hours between firings (default 24)"
    ),
    ends: str | None = typer.Option(None, "--ends", help="last day checked, YYYY-MM-DD"),
    rearm_pct: float | None = typer.Option(
        None, "--rearm-pct", help="crossings: percent back past the level before it fires again"
    ),
    if_no_prices: str = typer.Option(
        "refuse", "--if-no-prices", help="refuse | save: a ticker with no daily closes yet"
    ),
    user: str = _USER,
) -> None:
    """Create a rule on a ticker or one of the person's watchlists. It fires
    once and turns itself off unless --trigger every. A ticker with no daily
    closes in the lake is refused unless --if-no-prices save (fetch them
    first with `stonks ingest prices`)."""
    from stonks.app.price_alerts import PriceAlertCreate

    context, service = _service()
    principal = _principal(context, user)
    try:
        body = PriceAlertCreate(
            condition=condition,  # type: ignore[arg-type]
            ticker=ticker,
            watchlist_id=watchlist,
            level=level,
            pct=pct,
            window_days=window_days,
            days_ahead=days_ahead,
            name=name,
            trigger_mode=trigger,  # type: ignore[arg-type]
            cooldown_hours=cooldown_hours,
            expires_on=ends,  # type: ignore[arg-type]
            rearm_pct=rearm_pct,
            if_no_prices=if_no_prices,  # type: ignore[arg-type]
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    rule = call(lambda: service.create(principal, body))
    console.print(f"[green]created[/green] {rule.id}: {_target(rule)} {rule.condition}")
    _print_when(rule.check_minutes_after_close)


@app.command("delete")
def delete(alert_id: str = typer.Argument(...), user: str = _USER) -> None:
    """Delete one of the person's rules."""
    context, service = _service()
    principal = _principal(context, user)
    call(lambda: service.delete(principal, alert_id))
    console.print(f"deleted {alert_id}")


@app.command("events")
def events(
    user: str = _USER,
    limit: int = typer.Option(20, "--limit", min=1, max=500),
    as_json: bool = JSON_FLAG,
) -> None:
    """When the person's rules fired, newest first."""
    context, service = _service()
    principal = _principal(context, user)
    page = call(lambda: service.events(principal, rule_id=None, limit=limit, offset=0))
    if as_json:
        print_json(page)
        return
    if not page.items:
        console.print("no price alert has fired yet")
        return
    for e in page.items:
        price = "" if e.price is None else f" {e.price:g}"
        console.print(f"{e.observed_at} {e.ticker}{price}: {e.detail} ({e.rule_id})")


@app.command("run")
@through_app(app_writes.price_alerts_run)
def run(
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD; default today"),
) -> None:
    """Check every enabled rule of every person against the latest closes
    and send what fired (the scheduler's price_alerts job)."""
    day = parse_day(as_of or None, "--as-of")
    _, service = _service()
    out = call(lambda: service.evaluate(None, day))
    console.print(
        f"{out.rules} rules, {out.checked} checked, {out.fired} fired, {out.published} sent"
    )
