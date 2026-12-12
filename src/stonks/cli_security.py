"""``stonks security``: master key rotation (REQ-ACCT-SEC-2, docs/security.md).

``rewrap`` seals every stored secret (second factors, broker credentials,
calendar links, queued account emails) again under the first key of
``STONKS_SECRET_KEYS`` and lists the keys still in use, so the old key can
be dropped once only the new one is left. It runs as the operator, or as
the admin named by ``stonks --as``, and is audited."""

from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

from stonks import cli_common

app = typer.Typer(help="Master key rotation for stored secrets", no_args_is_help=True)


@app.command("rewrap")
def rewrap_command(
    dry_run: bool = typer.Option(False, "--dry-run", help="count what would change, write nothing"),
) -> None:
    """Seal every stored secret again under the active (first) master key."""
    from stonks.security import SecretBox, SecretBoxError
    from stonks.security.rewrap import rewrap

    try:
        box = SecretBox.from_env()
    except SecretBoxError as exc:
        raise typer.BadParameter(str(exc)) from None
    context = cli_common.shell_context()
    with context.state() as state:
        report = rewrap(state, box, actor=cli_common.shell_actor(), dry_run=dry_run)
    table = Table("secrets", "re-wrapped", "already current", "cannot open")
    for column in report.columns:
        table.add_row(column.name, str(column.rewrapped), str(column.current), str(column.failed))
    console = Console()
    console.print(table)
    verb = "would be re-wrapped" if dry_run else "re-wrapped"
    console.print(f"{report.rewrapped} {verb} under key {report.active_key_id}")
    in_use = ", ".join(sorted(report.keys_in_use)) or "none"
    console.print(f"keys still sealing a secret: {in_use}")
    old = sorted(report.keys_in_use - {report.active_key_id})
    if report.failed:
        console.print(
            f"{report.failed} secrets open with no key you gave; add the missing key back, "
            "or reset them (stonks users reset-2fa --all for second factors)"
        )
    elif not old and not dry_run:
        console.print("every secret uses the active key; older keys can be dropped")
