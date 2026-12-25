"""``stonks telegram``: link codes, link status and the bot's poll loop
(roadmap 20.3). Mounted by :mod:`stonks.cli`.

The shell is the operator, so ``--user`` names whose chat a command is
about. The bot token comes from ``STONKS_TELEGRAM_BOT_TOKEN`` only."""

from __future__ import annotations

from typing import Any

import typer

from stonks import cli_common
from stonks.cli_common import JSON_FLAG, console, err_console, print_json
from stonks.core.progress import counted

app = typer.Typer(help="Telegram bot: link a chat and run the bot", no_args_is_help=True)

_USER = typer.Option(..., "--user", help="the user (email or id)")


def _user_id(context: Any, user: str) -> str:
    from stonks.accounts import NotFound, UserRepository

    with context.state() as state:
        users = UserRepository(state)
        try:
            return (users.get_by_email(user) if "@" in user else users.get(user)).id
        except NotFound:
            raise typer.BadParameter(f"no user {user!r}", param_hint="--user") from None


@app.command("link-code")
def link_code(user: str = _USER) -> None:
    """Make a one-time code. Send /link CODE to the bot from the chat."""
    from stonks.telegram.links import LinkStore
    from stonks.telegram.settings import bot_configured

    context = cli_common.shell_context()
    uid = _user_id(context, user)
    if not bot_configured():
        err_console.print("[yellow]note[/yellow]: STONKS_TELEGRAM_BOT_TOKEN is not set here")
    with context.state() as state:
        code, expires = LinkStore(state).create_code(
            uid, minutes=context.settings.telegram.link_code_minutes, actor=cli_common.shell_actor()
        )
    console.print(f"code [bold]{code}[/bold], valid until {expires.isoformat()}")
    console.print(f"send: /link {code}")


@app.command("status")
def status(user: str = _USER, as_json: bool = JSON_FLAG) -> None:
    """Show the bot's configuration and the user's linked chat."""
    from stonks.telegram.links import LinkStore
    from stonks.telegram.settings import bot_configured

    context = cli_common.shell_context()
    uid = _user_id(context, user)
    with context.state() as state:
        link = LinkStore(state).for_user(uid)
    cfg = context.settings.telegram
    if as_json:
        print_json({"token_set": bot_configured(), "polling_enabled": cfg.enabled, "link": link})
        return
    console.print(f"token set: {bot_configured()}, polling enabled: {cfg.enabled}")
    if link is None:
        console.print("no chat linked")
    else:
        name = f"@{link.username}" if link.username else "(no username)"
        console.print(f"linked to {name} since {link.linked_at.isoformat()}")


@app.command("unlink")
def unlink(user: str = _USER) -> None:
    """Unlink the user's chat."""
    from stonks.telegram.links import LinkStore

    context = cli_common.shell_context()
    uid = _user_id(context, user)
    with context.state() as state:
        done = LinkStore(state).unlink_user(uid, actor=cli_common.shell_actor())
    console.print("unlinked" if done else "no chat was linked")


@app.command("poll")
def poll(once: bool = typer.Option(False, "--once", help="one round, then exit")) -> None:
    """Run the bot in the foreground (long polling, no webhook needed).
    Don't run it next to a `stonks serve` that has \\[telegram].enabled on."""
    from stonks.telegram.bot import build_bot

    context = cli_common.shell_context()
    bot = build_bot(context, context.settings.telegram)
    if bot is None:
        raise typer.BadParameter("set STONKS_TELEGRAM_BOT_TOKEN first")
    if once:
        handled = bot.poll_once(timeout=0)
        console.print(f"handled {counted(handled, 'update')}")
        return
    console.print("polling Telegram, Ctrl+C to stop")
    try:
        while True:
            bot.poll_once()
    except KeyboardInterrupt:
        console.print("stopped")
