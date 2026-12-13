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
- :class:`ExitCode` is the one table of exit codes (REQ-API-CLI-18). The
  same table is in docs/operations.md "Exit codes".
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from enum import IntEnum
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
