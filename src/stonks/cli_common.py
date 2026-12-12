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
- :func:`cli_actor` names the shell user in audit rows, and
  :func:`audit_shell` writes one audit row for a shell command that
  changed stored data by hand (P41).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

if TYPE_CHECKING:
    from stonks.app.context import AppContext

DAY_FORMAT_ERROR = "expected YYYY-MM-DD"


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


def cli_actor() -> str:
    """``cli:<os user>``: who a shell command is audited under."""
    import getpass

    try:
        return f"cli:{getpass.getuser()}"
    except Exception:  # no login name (some containers and services)
        return "cli"


def audit_shell(
    state_path: str | Path,
    action: str,
    target_kind: str,
    target_id: str | None,
    details: Mapping[str, Any] | None = None,
) -> bool:
    """One ``audit_log`` row under :func:`cli_actor` in the state DB at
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
            AuditLog(state).record(cli_actor(), action, target_kind, target_id, details=details)
    except Exception as exc:
        get_logger("stonks.cli").error(
            "cli.audit_failed", action=action, error_type=type(exc).__name__, error=str(exc)
        )
        typer.echo(f"warning: the audit row for {action} was not written ({exc})", err=True)
        return False
    return True
