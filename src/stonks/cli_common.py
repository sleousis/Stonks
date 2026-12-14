"""Shared plumbing for the ``stonks`` command modules.

Every ``cli_*`` module opens the app the same way, maps service errors to a
usage error the same way and parses dates and comma lists the same way.
This module is the one copy of each. It is transport only: no business
logic lives here, and heavy imports stay inside the functions so
``stonks --help`` stays fast.

- :func:`shell_context` builds the ``AppContext`` from the shell's settings
  and migrates the state (and, when asked, the lake).
- :func:`service` does that and builds one service on the context.
- :func:`call` runs a service call and turns its refusals into a usage
  error (exit code 2, no traceback).
- :func:`parse_day`, :func:`require_day` and :func:`split_csv` parse
  option values.
- :func:`app_client` and :func:`ask_app` talk to the running app, for the
  commands only the app itself can do.
- :class:`ExitCode` is the one table of exit codes (REQ-API-CLI-18). The
  same table is in docs/operations.md "Exit codes".
- :func:`shell_actor_name` names the shell user in audit rows, and
  :func:`audit_shell` writes one audit row for a shell command that
  changed stored data by hand (P41).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

if TYPE_CHECKING:
    from stonks.app.context import AppContext

DAY_FORMAT_ERROR = "expected YYYY-MM-DD"


class ExitCode(IntEnum):
    """Every exit code a ``stonks`` command uses (REQ-API-CLI-18).

    docs/operations.md "Exit codes" lists the same table, and a unit test
    keeps the two and the command modules in step."""

    #: The command did what it was asked.
    OK = 0
    #: A check failed or the work did not finish (a failed health check,
    #: drift over tolerance, a refused job).
    FAILED = 1
    #: The command line was wrong, or the service refused the input.
    USAGE = 2
    #: Another process holds what the command needs: the running app holds
    #: the lake, or ``stonks serve`` could not start.
    BUSY = 3
    #: ``stonks serve`` stopped so the launcher starts it again (the
    #: deployer's restart contract, ``autodeploy/contract.py``).
    RESTART = 75
    #: Stopped with Ctrl+C.
    INTERRUPTED = 130


def shell_actor_name() -> str:
    """``cli:<os user>``: who a shell command is audited under."""
    import getpass

    try:
        return f"cli:{getpass.getuser()}"
    except Exception:  # no login name (some containers and services)
        return "cli"


def shell_context(
    *, migrate_state: bool = True, migrate_lake: bool = False, settings: Any = None
) -> AppContext:
    """The app context for a shell command.

    ``settings`` defaults to the shell's own (``stonks.cli._settings``: the
    ``.env``, TOML and the console's overrides). The state is migrated
    unless ``migrate_state`` is false, and the lake too when
    ``migrate_lake`` is true."""
    from stonks.app.context import AppContext

    if settings is None:
        from stonks.cli import _settings

        settings = _settings()
    context = AppContext(settings)
    if migrate_state:
        with context.state() as state:
            state.migrate()
    if migrate_lake:
        with context.lake() as lake:
            lake.migrate()
    return context


def service[T](
    factory: Callable[[AppContext], T],
    *,
    migrate_state: bool = True,
    migrate_lake: bool = False,
    settings: Any = None,
) -> tuple[AppContext, T]:
    """:func:`shell_context` plus one service built on it."""
    context = shell_context(
        migrate_state=migrate_state, migrate_lake=migrate_lake, settings=settings
    )
    return context, factory(context)


def call[T](fn: Callable[[], T]) -> T:
    """Run a service call. A refusal becomes a usage error with its text.

    Covers ``AppError`` (and so ``PermissionDenied``), a pydantic
    validation error (its first message) and a plain ``ValueError``.
    Anything else is a bug and keeps its traceback."""
    from pydantic import ValidationError as PydanticValidationError

    from stonks.app.errors import AppError
    from stonks.auth.errors import PermissionDenied

    try:
        return fn()
    except (AppError, PermissionDenied) as exc:
        raise typer.BadParameter(str(exc)) from None
    except PydanticValidationError as exc:
        # a subclass of ValueError, so it comes first
        raise typer.BadParameter(exc.errors()[0]["msg"]) from None
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None


def app_client(server: str | None, connect: Callable[[str, str], Any] | None = None) -> Any:
    """A client of the running app at ``server``, else the URL the
    environment or the settings name. It carries ``STONKS_CLI_TOKEN`` and
    exits with 2 when there is none. ``connect`` replaces the client (tests)."""
    import os

    from stonks.auth.client_token import client_token
    from stonks.cli import _settings
    from stonks.scheduling.api_client import SchedulerApiClient
    from stonks.scheduling.config import resolved_api_url

    settings = _settings()
    url = server or resolved_api_url(settings.scheduler, os.environ) or settings.mcp.api_url
    token = client_token()
    if token is None:
        typer.echo(
            "STONKS_CLI_TOKEN is not set: the app needs an admin's personal API token", err=True
        )
        raise typer.Exit(code=ExitCode.USAGE)
    try:
        return connect(url, token) if connect else SchedulerApiClient(url, token=token)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=ExitCode.USAGE) from exc


def ask_app(client: Any, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the running app; a refusal or an unreachable app exits with 2."""
    from stonks.scheduling.api_client import SchedulerApiError

    try:
        return client.get(path) if method == "GET" else client.post(path, body or {})
    except SchedulerApiError as exc:
        typer.echo(f"the app refused: {exc}", err=True)
        raise typer.Exit(code=ExitCode.USAGE) from exc


def require_day(value: str, flag: str) -> date:
    """A ``YYYY-MM-DD`` option value, else a usage error naming ``flag``."""
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise typer.BadParameter(DAY_FORMAT_ERROR, param_hint=flag) from None


def parse_day(value: str | None, flag: str) -> date | None:
    """:func:`require_day` for an optional value: ``None`` stays ``None``."""
    return None if value is None else require_day(value, flag)


def split_csv(value: str | None) -> list[str]:
    """A comma-separated option as a list, items stripped, empty ones dropped."""
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def audit_shell(
    state_path: str | Path,
    action: str,
    target_kind: str,
    target_id: str | None,
    details: Mapping[str, Any] | None = None,
) -> bool:
    """One ``audit_log`` row under :func:`shell_actor_name` in the state DB at
    ``state_path`` (migrated first). The change it records is already
    made, so a row that cannot be written is a warning, never a failed
    command. ``True`` when the row was written."""
    from stonks.accounts.audit import AuditLog
    from stonks.logging import get_logger
    from stonks.store.state import SqliteState

    try:
        Path(state_path).parent.mkdir(parents=True, exist_ok=True)
        with SqliteState(state_path) as state:
            state.migrate()
            AuditLog(state).record(
                shell_actor_name(), action, target_kind, target_id, details=details
            )
    except Exception as exc:
        get_logger("stonks.cli").error(
            "cli.audit_failed", action=action, error_type=type(exc).__name__, error=str(exc)
        )
        typer.echo(f"warning: the audit row for {action} was not written ({exc})", err=True)
        return False
    return True
