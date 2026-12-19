"""``stonks tax``: tax settings, yearly tax exports and the open-lot
report per portfolio (roadmap 20.5, 13.12).

Mounted by :mod:`stonks.cli`. Every command runs as the operator
(``service:cli``, every book) unless ``--user`` names a user, who then only
reaches their own portfolios. Not tax advice."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import typer

from stonks.cli_common import JSON_FLAG, console, err_console, print_json

app = typer.Typer(help="Tax settings and yearly tax exports", no_args_is_help=True)

_USER = typer.Option(
    None, "--user", help="act as this user (email or id); default: the operator (service:cli)"
)
_PORTFOLIO = typer.Option(
    None, "--portfolio", help="portfolio id; default: the default book (or the user's own)"
)
_YEAR = typer.Option(..., "--year", min=1900, max=2200, help="calendar year, e.g. 2025")
_OUT = typer.Option(None, "--out", help="write the CSV to this file instead of stdout")
_ZIP = typer.Option(
    None, "--out", help="write the ZIP here; default tax-pack-<portfolio>-<year>.zip"
)


def _service() -> tuple[Any, Any]:
    from stonks.app.context import AppContext
    from stonks.app.tax import TaxService
    from stonks.cli import _settings

    context = AppContext(_settings())
    with context.state() as state:
        state.migrate()
    return context, TaxService(context)


def _target(context: Any, user: str | None, portfolio: str | None) -> tuple[Any, str]:
    from stonks.cli_tca import _portfolio, _who

    scope = _who(context, user)
    return scope, _portfolio(context, scope, portfolio)


def _call(fn: Any) -> Any:
    from stonks.cli_tca import _call as call

    return call(fn)


def _emit(text: str, out: Path | None) -> None:
    if out is None:
        typer.echo(text, nl=False)
        return
    out.write_text(text, encoding="utf-8")
    err_console.print(f"wrote {out}")


@app.command("gains")
def gains(
    year: int = _YEAR,
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
    out: Path | None = _OUT,
    as_json: bool = JSON_FLAG,
) -> None:
    """Realized gains per lot disposed in the year, as CSV."""
    context, service = _service()
    _, pf = _target(context, user, portfolio)
    if as_json:
        print_json(_call(lambda: service.gains_list(pf, year)))
        return
    _emit(_call(lambda: service.gains_csv(pf, year)), out)


@app.command("dividends")
def dividends(
    year: int = _YEAR,
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
    out: Path | None = _OUT,
    as_json: bool = JSON_FLAG,
) -> None:
    """Dividends and withholding with an ex-date in the year, as CSV."""
    context, service = _service()
    _, pf = _target(context, user, portfolio)
    if as_json:
        print_json(_call(lambda: service.dividends_list(pf, year)))
        return
    _emit(_call(lambda: service.dividends_csv(pf, year)), out)


@app.command("lots")
def lots(
    as_of: str | None = typer.Option(
        None, "--as-of", help="report day (YYYY-MM-DD); default today"
    ),
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
    out: Path | None = _OUT,
    as_json: bool = JSON_FLAG,
) -> None:
    """Open lots with cost basis and holding period on a day, as CSV."""
    from datetime import date

    try:
        day = date.fromisoformat(as_of) if as_of else None
    except ValueError:
        raise typer.BadParameter("use YYYY-MM-DD", param_hint="--as-of") from None
    context, service = _service()
    _, pf = _target(context, user, portfolio)
    if as_json:
        print_json(_call(lambda: service.open_lots_list(pf, day)))
        return
    _emit(_call(lambda: service.open_lots_csv(pf, day)), out)


@app.command("pack")
def pack(
    year: int = _YEAR,
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
    out: Path | None = _ZIP,
) -> None:
    """The year's gains, dividends, open lots, fees and interest as one ZIP."""
    context, service = _service()
    _, pf = _target(context, user, portfolio)
    body = _call(lambda: service.pack(pf, year))
    target = out or Path(f"tax-pack-{pf}-{year}.zip")
    target.write_bytes(body)
    err_console.print(f"wrote {target}")


@app.command("settings")
def settings(
    portfolio: str | None = _PORTFOLIO,
    user: str | None = _USER,
    base_currency: str | None = typer.Option(None, "--base-currency", help="e.g. EUR"),
    jurisdiction: str | None = typer.Option(None, "--jurisdiction", help="us | eu | uk | cy"),
    lot_method: str | None = typer.Option(None, "--lot-method", help="fifo | specific"),
    wash_sales: bool | None = typer.Option(
        None, "--wash-sales/--no-wash-sales", help="US wash sale adjustment"
    ),
    domicile: str | None = typer.Option(
        None, "--domicile", help="cy only: domiciled | non_domiciled (SDC on dividends)"
    ),
    as_json: bool = JSON_FLAG,
) -> None:
    """Show a portfolio's tax settings, or change the ones you pass."""
    from pydantic import ValidationError as PydanticError

    from stonks.app.tax import TaxSettingsUpdate

    context, service = _service()
    scope, pf = _target(context, user, portfolio)
    changes = {
        "base_currency": base_currency.upper() if base_currency else None,
        "jurisdiction": jurisdiction,
        "lot_method": lot_method,
        "wash_sales": wash_sales,
        "domicile": domicile,
    }
    if any(v is not None for v in changes.values()):
        try:
            body = TaxSettingsUpdate(**changes)  # type: ignore[arg-type]
        except PydanticError as exc:
            raise typer.BadParameter(str(exc)) from None
        view = _call(lambda: service.update_settings(scope, pf, body))
    else:
        view = _call(lambda: service.settings(pf))
    if as_json:
        print_json(view)
        return
    console.print(
        f"{view.portfolio_id}: base {view.base_currency}, {view.jurisdiction}, "
        f"lots {view.lot_method}, wash sales {'on' if view.wash_sales else 'off'}"
        + (f", {view.domicile.replace('_', '-')}" if view.jurisdiction == "cy" else "")
    )
    if view.exemption:
        console.print(view.exemption)
    if view.adviser_note:
        console.print(view.adviser_note)
    if view.matching_rule:
        console.print(view.matching_rule)
