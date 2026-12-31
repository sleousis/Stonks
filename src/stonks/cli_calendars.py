"""``stonks calendars``: earnings, ex-dividend dates, economic releases and
news (roadmap 20.7). Mounted by :mod:`stonks.cli`.

Reads run as the owner unless ``--user`` names someone, who then sees
their own holdings and watchlists. ``refresh`` writes the lake, so it
needs the lake free (stop ``stonks serve`` or use the API)."""

from __future__ import annotations

from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_common import (
    JSON_FLAG,
    call,
    check_tickers,
    console,
    parse_day,
    print_json,
    split_csv,
)
from stonks.cli_forward import through_app

app = typer.Typer(help="Event calendars and news", no_args_is_help=True)

_USER = typer.Option(None, "--user", help="act as this user (email or id); default: the owner")
_SCOPE = typer.Option("holdings", "--scope", help="holdings | watchlists | tickers | all")
_TICKERS = typer.Option(
    None, "--tickers", callback=check_tickers, help="comma-separated instrument ids (scope tickers)"
)
_WATCHLIST = typer.Option(None, "--watchlist", help="one watchlist id (scope watchlists)")
_PORTFOLIO = typer.Option(None, "--portfolio", help="one portfolio id (scope holdings)")


def cli_principal(context: Any, user: str | None) -> Any:
    """The shell's admin (the owner, or ``stonks --as``), or the named user
    with their role's rights."""
    from stonks.accounts import NotFound, UserRepository
    from stonks.auth import Principal
    from stonks.auth.principal import ROLE_SCOPES

    if user is None:
        return cli_common.shell_principal()
    with context.state() as state:
        users = UserRepository(state)
        try:
            found = users.get_by_email(user) if "@" in user else users.get(user)
        except NotFound:
            raise typer.BadParameter(f"no user {user!r}", param_hint="--user") from None
    user_id, role = found.id, found.role
    return Principal.create(
        user_id=user_id,
        kind="human",
        role=role,
        scopes=ROLE_SCOPES[role],
        mfa_fresh=False,
        via="cli",
    )


def own_rankings(text: str, user: str | None = None) -> str:
    """``text`` (one factor, or a list of them) with each saved ranking
    system of ``user`` (default: the owner) written out whole, so a command
    needs no person after this (REQ-LEAD-RANK-2)."""
    from stonks.factors.ranking_ref import RANKING_PREFIX

    if RANKING_PREFIX not in text:
        return text
    from stonks.app.ranking import RankingService

    context = cli_common.shell_context()
    owner = cli_principal(context, user).user_id
    return RankingService(context).freeze_list(owner, text)


def own_params(params: dict[str, Any], user: str | None = None) -> dict[str, Any]:
    """Strategy ``params`` with each saved ranking system they name written
    out whole, as the app does when a test starts (REQ-LEAD-RANK-6)."""
    from stonks.factors.ranking_ref import RANKING_PREFIX

    if not any(isinstance(v, str) and RANKING_PREFIX in v for v in params.values()):
        return params
    from stonks.app.ranking import RankingService

    context = cli_common.shell_context()
    owner = cli_principal(context, user).user_id
    return RankingService(context).pin_params(owner, params)


def _service() -> tuple[Any, Any]:
    from stonks.app.calendars import CalendarService

    return cli_common.service(CalendarService)


def _filter(scope: str, tickers: str | None, watchlist: str | None, portfolio: str | None) -> Any:
    from stonks.app.calendars import CalendarFilter

    return call(
        lambda: CalendarFilter.model_validate(
            {
                "scope": scope,
                "tickers": split_csv(tickers),
                "watchlist_id": watchlist,
                "portfolio_id": portfolio,
            }
        )
    )


def _num(value: float | None) -> str:
    return "-" if value is None else f"{value:g}"


@app.command("show")
def show(
    scope: str = _SCOPE,
    tickers: str | None = _TICKERS,
    watchlist: str | None = _WATCHLIST,
    portfolio: str | None = _PORTFOLIO,
    start: str | None = typer.Option(None, "--start", help="first day (default today)"),
    end: str | None = typer.Option(None, "--end", help="last day (default two weeks on)"),
    countries: str | None = typer.Option(
        None, "--countries", help="economic events of these ISO alpha-2 codes"
    ),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """Earnings, ex-dividend dates and economic releases in a window."""
    context, service = _service()
    principal = cli_principal(context, user)
    flt = _filter(scope, tickers, watchlist, portfolio)
    view = call(
        lambda: service.calendar(
            principal,
            flt,
            start=parse_day(start, "--start"),
            end=parse_day(end, "--end"),
            countries=[c.upper() for c in split_csv(countries)] or None,
        )
    )
    if as_json:
        print_json(view)
        return
    earnings = Table(title=f"earnings {view.start} to {view.end}")
    for col in ("date", "ticker", "name", "when", "EPS est.", "EPS actual"):
        earnings.add_column(col)
    for e in view.earnings:
        earnings.add_row(
            str(e.report_date),
            e.ticker,
            e.name or "",
            e.before_after_market or "",
            _num(e.eps_estimate),
            _num(e.eps_actual),
        )
    console.print(earnings)
    dividends = Table(title="ex-dividend")
    for col in ("ex date", "ticker", "amount", "pay date"):
        dividends.add_column(col)
    for d in view.dividends:
        dividends.add_row(str(d.ex_date), d.ticker, _num(d.amount), str(d.pay_date or ""))
    console.print(dividends)
    economic = Table(title="economic releases")
    for col in ("time (UTC)", "country", "event", "estimate", "previous", "actual"):
        economic.add_column(col)
    for x in view.economic:
        economic.add_row(
            x.event_time.strftime("%Y-%m-%d %H:%M"),
            x.country,
            x.event_type,
            _num(x.estimate),
            _num(x.previous),
            _num(x.actual),
        )
    console.print(economic)
    if view.truncated:
        console.print("[yellow]truncated: narrow the scope or the window[/yellow]")


@app.command("news")
def news(
    scope: str = _SCOPE,
    tickers: str | None = _TICKERS,
    watchlist: str | None = _WATCHLIST,
    portfolio: str | None = _PORTFOLIO,
    limit: int = typer.Option(20, "--limit", min=1, max=200),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """The newest articles on the scope's tickers."""
    context, service = _service()
    principal = cli_principal(context, user)
    flt = _filter(scope, tickers, watchlist, portfolio)
    view = call(lambda: service.news(principal, flt, limit=limit))
    if as_json:
        print_json(view)
        return
    table = Table(title=f"news ({len(view.tickers)} tickers)")
    for col in ("published", "ticker", "sentiment", "title"):
        table.add_column(col)
    for n in view.items:
        table.add_row(
            n.published_at.strftime("%Y-%m-%d %H:%M"), n.ticker, _num(n.sentiment), n.title
        )
    console.print(table)


@app.command("earnings-check")
def earnings_check(
    tickers: str = typer.Argument(
        ..., callback=check_tickers, help="comma-separated instrument ids"
    ),
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """Which tickers report earnings before the next open of their market."""
    context, service = _service()
    principal = cli_principal(context, user)
    view = call(lambda: service.earnings_warnings(principal, split_csv(tickers)))
    if as_json:
        print_json(view)
        return
    if not view.warnings:
        console.print("no earnings before the next open")
        return
    for w in view.warnings:
        when = w.before_after_market or "time not given"
        console.print(
            f"[yellow]{w.ticker}[/yellow]: reports {w.report_date} ({when}), "
            f"next open {w.next_open:%Y-%m-%d %H:%M} UTC"
        )


@app.command("refresh")
@through_app(app_writes.calendars_refresh)
def refresh(
    source: str = typer.Option("eodhd", "--source", help="data source id"),
    start: str | None = typer.Option(None, "--start", help="first day (default a week ago)"),
    end: str | None = typer.Option(None, "--end", help="last day (default five weeks on)"),
    tickers: str | None = typer.Option(
        None, "--tickers", callback=check_tickers, help="only these tickers"
    ),
    countries: str | None = typer.Option(None, "--countries", help="ISO alpha-2 codes"),
    alerts: bool = typer.Option(True, "--alerts/--no-alerts", help="send event notifications"),
) -> None:
    """Pull the calendars into the lake, then send the upcoming-event
    notifications (the scheduler's calendars_refresh job)."""
    from stonks.app.calendars import CalendarRefreshRequest

    context, service = _service()
    request = call(
        lambda: CalendarRefreshRequest.model_validate(
            {
                "source": source,
                "start": parse_day(start, "--start"),
                "end": parse_day(end, "--end"),
                "tickers": split_csv(tickers) or None,
                "countries": [c.upper() for c in split_csv(countries)] or None,
                "alerts": alerts,
            }
        )
    )
    with context.lake() as lake:
        lake.migrate()
    view = call(lambda: service.refresh(request))
    console.print(
        f"run {view.run_id}: {view.status}, {view.calendars_ok} ok, "
        f"{view.calendars_failed} failed {view.failed or ''}"
    )
    if view.alerts is not None:
        console.print(f"event alerts sent: {view.alerts.sent}")
