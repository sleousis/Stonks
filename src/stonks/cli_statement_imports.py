"""``stonks imports``: CSV statements from brokers without an API
(roadmap 23.17). Mounted by :mod:`stonks.cli`.

``preview`` shows each row as new, duplicate or skipped and writes
nothing. ``commit`` imports the new rows, ``list`` shows your imports and
``undo`` removes exactly the rows one import added (``--confirm`` when a
later import or a journal review depends on them), ``map`` gives an
uncovered instrument a ticker by hand, and ``presets`` lists
the broker exports read without a mapping (``--preset degiro_transactions``,
or found from the headers). ``save-mapping`` keeps a column mapping under a
name for the next file with the same headers, ``mappings`` lists them and
``delete-mapping`` forgets one. Commands act as the owner unless ``--user``
names someone."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer
from rich.table import Table

from stonks import cli_common
from stonks.cli_calendars import call, cli_principal
from stonks.cli_common import JSON_FLAG, console, print_json

app = typer.Typer(help="CSV statement imports for brokers without an API", no_args_is_help=True)

_USER = typer.Option(None, "--user", help="act as this user (email or id); default: the owner")
_MAPPING = typer.Option(
    None,
    "--mapping",
    help='column mapping as JSON, e.g. {"date": "Date", "type": "Action", ...};'
    " blank guesses it from the headers",
)
_PRESET = typer.Option(
    None,
    "--preset",
    help="a broker export preset (see `stonks imports presets`), or auto;"
    " blank finds one from the headers, else guesses a mapping",
)
_AS_OF = typer.Option(
    None, "--as-of", help="the day a holdings export (DEGIRO Portfolio) describes; default today"
)
_SAVED = typer.Option(
    None, "--saved-mapping", help="the id of a saved column mapping (see `stonks imports mappings`)"
)
_HEADERS_FILE = typer.Option(..., "--file", help="a CSV file whose headers the mapping reads")
_PORTFOLIO = typer.Option(None, "--portfolio", help="a portfolio made by an earlier import")
_NEW = typer.Option(None, "--new", help="import into a new portfolio with this name")
_CURRENCY = typer.Option("USD", "--currency", help="currency of a new portfolio")
_FILE = typer.Argument(..., help="the CSV file")


def _service() -> tuple[Any, Any]:
    from stonks.app.statement_imports import StatementImportService

    return cli_common.service(StatementImportService)


def _request(
    file: Path,
    mapping: str | None,
    portfolio: str | None,
    new: str | None,
    currency: str,
    preset: str | None = None,
    as_of: str | None = None,
    saved_mapping: str | None = None,
) -> Any:
    from stonks.app.statement_imports import StatementImportRequest

    try:
        content = file.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise typer.BadParameter(str(exc), param_hint="FILE") from None
    body: dict[str, Any] = {
        "content": content,
        "filename": file.name,
        "portfolio_id": portfolio,
        "new_portfolio": new,
        "currency": currency,
        "preset": preset,
        "as_of": as_of,
        "saved_mapping": saved_mapping,
    }
    if mapping is not None:
        try:
            body["mapping"] = json.loads(mapping)
        except json.JSONDecodeError as exc:
            raise typer.BadParameter(f"not JSON: {exc}", param_hint="--mapping") from None
    return call(lambda: StatementImportRequest.model_validate(body))


@app.command("preview")
def preview(
    file: Path = _FILE,
    mapping: str | None = _MAPPING,
    portfolio: str | None = _PORTFOLIO,
    new: str | None = _NEW,
    currency: str = _CURRENCY,
    preset: str | None = _PRESET,
    as_of: str | None = _AS_OF,
    saved_mapping: str | None = _SAVED,
    user: str | None = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """Show what an import would do. Writes nothing."""
    request = _request(file, mapping, portfolio, new, currency, preset, as_of, saved_mapping)
    context, service = _service()
    out = call(lambda: service.preview(cli_principal(context, user), request))
    if as_json:
        print_json(out)
        return
    if out.preset_label:
        console.print(f"read as {out.preset_label} ({out.locale})")
    elif out.saved_mapping is not None:
        console.print(f"read with your saved mapping {out.saved_mapping.name!r}")
    elif out.guessed and out.mapping is not None:
        console.print(f"guessed mapping: {out.mapping.model_dump_json(exclude_defaults=True)}")
    table = Table(title=f"{out.new} new, {out.duplicate} duplicate, {out.skipped} skipped")
    for col in ("line", "status", "kind", "day", "symbol", "quantity", "amount", "reason"):
        table.add_column(col)
    for r in out.rows:
        table.add_row(
            str(r.line),
            r.status,
            r.kind or "",
            str(r.day or ""),
            r.ticker or r.symbol or "",
            "" if r.quantity is None else f"{r.quantity:g}",
            "" if r.amount is None else f"{r.amount:g}",
            r.reason or "",
        )
    console.print(table)
    if out.unmapped:
        console.print(f"not covered (kept by symbol): {', '.join(out.unmapped)}")
    for note in out.notes:
        console.print(note)


@app.command("commit")
def commit(
    file: Path = _FILE,
    mapping: str | None = _MAPPING,
    portfolio: str | None = _PORTFOLIO,
    new: str | None = _NEW,
    currency: str = _CURRENCY,
    preset: str | None = _PRESET,
    as_of: str | None = _AS_OF,
    saved_mapping: str | None = _SAVED,
    user: str | None = _USER,
) -> None:
    """Import the new rows of a CSV statement."""
    request = _request(file, mapping, portfolio, new, currency, preset, as_of, saved_mapping)
    context, service = _service()
    out = call(lambda: service.commit(cli_principal(context, user), request))
    console.print(
        f"imported {out.id} into {out.portfolio_name or out.portfolio_id}: {out.rows_added} added,"
        f" {out.rows_duplicate} duplicate, {out.rows_skipped} skipped"
    )


@app.command("presets")
def list_presets(user: str | None = _USER, as_json: bool = JSON_FLAG) -> None:
    """The broker exports read without a column mapping, and where to find them."""
    context, service = _service()
    rows = call(lambda: service.presets(cli_principal(context, user)))
    if as_json:
        print_json(rows)
        return
    table = Table(title="broker export presets")
    for col in ("preset", "broker", "export", "kind", "how to export"):
        table.add_column(col, overflow="fold")
    for p in rows:
        table.add_row(p.id, p.broker, p.label, p.kind, p.how_to_export)
    console.print(table)


@app.command("list")
def list_imports(user: str | None = _USER, as_json: bool = JSON_FLAG) -> None:
    """Your CSV imports, newest first."""
    context, service = _service()
    rows = call(lambda: service.list(cli_principal(context, user)))
    if as_json:
        print_json(rows)
        return
    if not rows:
        console.print("no imports")
        return
    table = Table(title="statement imports")
    for col in ("id", "portfolio", "file", "added", "duplicate", "skipped", "dates", "undone"):
        table.add_column(col)
    for r in rows:
        table.add_row(
            r.id,
            r.portfolio_name or r.portfolio_id,
            r.filename or "",
            str(r.rows_added),
            str(r.rows_duplicate),
            str(r.rows_skipped),
            f"{r.first_date or ''} to {r.last_date or ''}",
            str(r.undone_at.date()) if r.undone_at else "",
        )
    console.print(table)


@app.command("undo")
def undo(
    import_id: str = typer.Argument(...),
    confirm: bool = typer.Option(
        False, "--confirm", help="undo even when a later import or a journal review depends on it"
    ),
    user: str | None = _USER,
) -> None:
    """Remove exactly the rows one import added. Refused, with the reason,
    when a later import or a journal review depends on them."""
    context, service = _service()
    out = call(lambda: service.undo(cli_principal(context, user), import_id, confirm=confirm))
    console.print(f"undid {out.id}: {out.rows_added} rows removed")


@app.command("save-mapping")
def save_mapping(
    name: str = typer.Argument(..., help="a name for the mapping"),
    file: Path = _HEADERS_FILE,
    mapping: str = typer.Option(..., "--mapping", help="the column mapping as JSON"),
    user: str | None = _USER,
) -> None:
    """Keep a column mapping under a name. The next file with the same
    headers is read with it."""
    from stonks.app.statement_imports import SavedMappingRequest
    from stonks.connections.statement_csv import read_headers

    try:
        headers = read_headers(file.read_text(encoding="utf-8-sig"))
        parsed = json.loads(mapping)
    except OSError as exc:
        raise typer.BadParameter(str(exc), param_hint="--file") from None
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"not JSON: {exc}", param_hint="--mapping") from None
    body = call(
        lambda: SavedMappingRequest.model_validate(
            {"name": name, "headers": headers, "mapping": parsed}
        )
    )
    context, service = _service()
    out = call(lambda: service.save_mapping(cli_principal(context, user), body))
    console.print(f"saved mapping {out.id} as {out.name!r}")


@app.command("mappings")
def list_mappings(user: str | None = _USER, as_json: bool = JSON_FLAG) -> None:
    """Your saved column mappings."""
    context, service = _service()
    rows = call(lambda: service.mappings(cli_principal(context, user)))
    if as_json:
        print_json(rows)
        return
    if not rows:
        console.print("no saved mappings")
        return
    table = Table(title="saved mappings")
    for col in ("id", "name", "headers", "last used"):
        table.add_column(col, overflow="fold")
    for m in rows:
        table.add_row(
            m.id, m.name, ", ".join(m.headers), str(m.last_used_at.date()) if m.last_used_at else ""
        )
    console.print(table)


@app.command("delete-mapping")
def delete_mapping(mapping_id: str = typer.Argument(...), user: str | None = _USER) -> None:
    """Forget one of your saved mappings."""
    context, service = _service()
    call(lambda: service.delete_mapping(cli_principal(context, user), mapping_id))
    console.print(f"deleted mapping {mapping_id}")


@app.command("map")
def map_symbol(
    raw_symbol: str = typer.Argument(..., help="the ISIN or symbol no ticker was found for"),
    ticker: str = typer.Argument(..., help="the ticker to use, e.g. ABI.BR"),
    user: str | None = _USER,
) -> None:
    """Give an uncovered instrument a ticker, without importing again."""
    from stonks.app.statement_imports import SymbolMappingRequest

    context, service = _service()
    body = SymbolMappingRequest(raw_symbol=raw_symbol, ticker=ticker)
    out = call(lambda: service.map_symbol(cli_principal(context, user), body))
    console.print(
        f"mapped {out.raw_symbol} to {out.ticker}: {out.rows_mapped} rows in"
        f" {', '.join(out.portfolio_ids)}"
    )
