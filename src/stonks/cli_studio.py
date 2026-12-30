"""``stonks studio``: what the shell does with strategies made in the Studio.

``tradingview`` prints a strategy as a TradingView script. The script goes to
standard output (or ``--out``) and what it leaves out goes to standard error,
so a redirected file holds the script only.
"""

from __future__ import annotations

from pathlib import Path

import typer

from stonks.cli_common import (
    JSON_FLAG,
    ExitCode,
    call,
    console,
    err_console,
    print_json,
    service,
    shell_principal,
)

app = typer.Typer(help="Strategies made in the Strategy Studio", no_args_is_help=True)

_OUT = typer.Option(None, "--out", help="Write the script to this file")


@app.callback()
def _group() -> None:
    """Keeps ``tradingview`` a subcommand while it is the only one."""


@app.command("tradingview")
def tradingview(
    item_id: str = typer.Argument(..., metavar="ID", help="A draft's id or a strategy's id"),
    out: Path | None = _OUT,
    as_json: bool = JSON_FLAG,
) -> None:
    """A strategy as a TradingView script (Pine), with what it leaves out.
    Nothing is sent to TradingView: paste the script there yourself."""
    from stonks.app.studio_tradingview import StudioTradingView

    _, scripts = service(StudioTradingView)
    result = call(lambda: scripts.of_either(item_id, shell_principal()))
    if as_json:
        if out is not None and result.script is not None:
            _write(out, result.script)
        print_json(result.model_dump(mode="json"))
        raise typer.Exit(ExitCode.OK if result.script else ExitCode.FAILED)
    for title, notes in (
        ("No script", result.refused),
        ("Not in the script", result.missing),
        ("Different from Stonks", result.different),
    ):
        if notes:
            err_console.print(f"{title}:")
            for note in notes:
                err_console.print(f"- {note.text.en}", markup=False, highlight=False)
    if result.script is None:
        raise typer.Exit(ExitCode.FAILED)
    if out is None:
        typer.echo(result.script, nl=False)
        return
    _write(out, result.script)
    console.print(f"Wrote {out}", markup=False, highlight=False, soft_wrap=True)


def _write(out: Path, script: str) -> None:
    try:
        out.write_text(script, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise typer.BadParameter(f"cannot write {out}: {exc.strerror}") from None
