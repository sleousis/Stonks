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
  option values, and :func:`check_tickers`, :func:`json_object` and
  :func:`bar_interval` refuse a bad one.
- :data:`console` prints results to stdout and :data:`err_console` prints
  errors and progress to stderr (REQ-API-CLI-5). Both leave color out when
  ``NO_COLOR`` is set or their stream is no terminal (REQ-API-CLI-6), and
  color never carries a meaning no word says (REQ-API-CLI-16).
- :data:`JSON_FLAG` is the ``--json`` option of every list or show command
  and :func:`print_json` its output (REQ-API-CLI-4).
- :func:`confirm` and :func:`typed_phrase` are the only two ways a command
  asks a question. Both refuse at once when nobody sits at a terminal, so
  a scheduled run never hangs on a prompt (REQ-API-CLI-9, REQ-API-CLI-17).
- :func:`app_client` and :func:`ask_app` talk to the running app, for the
  commands only the app itself can do.
- :func:`set_acting_admin` takes the root ``--as <email>`` option
  (REQ-ACCT-ROLE-11). :func:`shell_scope`, :func:`shell_principal` and
  :func:`shell_actor` are who a shell command acts as: the operator
  (``service:cli``, the bootstrap admin) or the named admin, whose id then
  goes on every audit row.
- :class:`ExitCode` is the one table of exit codes (REQ-API-CLI-18). The
  same table is in docs/operations.md "Exit codes".
- :func:`shell_actor_name` names the shell user in audit rows, and
  :func:`audit_shell` writes one audit row for a shell command that
  changed stored data by hand (P41).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

if TYPE_CHECKING:
    from stonks.accounts import Scope
    from stonks.app.context import AppContext
    from stonks.app.universes import UniverseService
    from stonks.auth import Principal

DAY_FORMAT_ERROR = "expected YYYY-MM-DD"

#: The audit actor of a shell command run without ``--as``.
OPERATOR_ACTOR = "service:cli"


@dataclass(frozen=True)
class ActingAdmin:
    """The admin named by ``stonks --as <email>``."""

    user_id: str
    email: str


_acting: ActingAdmin | None = None


def set_acting_admin(email: str | None, *, context: AppContext | None = None) -> None:
    """Act as the admin with ``email`` from now on (``None``: the operator).

    The person must exist, be an admin and be active, else a usage error
    naming ``--as``. Called by the root ``--as`` option of ``stonks``."""
    global _acting
    if email is None:
        _acting = None
        return
    from stonks.accounts import NotFound, Role, UserRepository
    from stonks.accounts.users import normalize_email

    ctx = context or shell_context(migrate_state=False)
    with ctx.state() as state:
        try:
            user = UserRepository(state).get_by_email(normalize_email(email))
        except NotFound:
            raise typer.BadParameter(f"no user {email!r}", param_hint="--as") from None
    if user.role is not Role.ADMIN:
        raise typer.BadParameter(f"{email} is not an admin", param_hint="--as")
    if user.status != "active" or user.deleted:
        raise typer.BadParameter(f"{email} is not active", param_hint="--as")
    _acting = ActingAdmin(user_id=user.id, email=user.email or email)


def acting_admin() -> ActingAdmin | None:
    """The admin named by ``--as``, or ``None`` for the operator."""
    return _acting


def shell_actor() -> str:
    """The audit actor of a shell command: ``service:cli``, or
    ``user:<id>`` of the admin named by ``--as``."""
    return f"user:{_acting.user_id}" if _acting is not None else OPERATOR_ACTOR


def shell_scope() -> Scope:
    """The shell's data scope: every book, like ``service:cli``. With
    ``--as`` the rights stay the same and audit rows name the admin."""
    from stonks.accounts import Scope

    return Scope.service("cli", acts_for=_acting.user_id if _acting is not None else None)


def shell_principal() -> Principal:
    """The shell as a person: the bootstrap admin, or the admin named by
    ``--as``. Never a fresh second factor, so step-up actions stay in the
    web app."""
    from stonks.accounts import DEFAULT_OWNER_ID, Role
    from stonks.auth import Principal
    from stonks.auth.principal import ROLE_SCOPES

    return Principal.create(
        user_id=_acting.user_id if _acting is not None else DEFAULT_OWNER_ID,
        kind="human",
        role=Role.ADMIN,
        scopes=ROLE_SCOPES[Role.ADMIN],
        mfa_fresh=False,
        via="cli",
    )


def person_principal(context: AppContext, user: str) -> Principal:
    """The person ``--user`` names (email or id), acting from the shell with
    their role's scopes. Never a fresh second factor."""
    from stonks.accounts import NotFound, UserRepository
    from stonks.auth import Principal
    from stonks.auth.principal import ROLE_SCOPES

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


class ExitCode(IntEnum):
    """Every exit code a ``stonks`` command uses (REQ-API-CLI-18).

    docs/operations.md "Exit codes" lists the same table, and a unit test
    keeps the two and the command modules in step."""

    #: The command did what it was asked.
    OK = 0
    #: A check failed or the work did not finish (a failed health check,
    #: drift over tolerance, a refused job).
    FAILED = 1
    #: The command line was wrong, or the service refused what was asked
    #: (not found, a conflict, a refused promotion).
    USAGE = 2
    #: Another process holds what the command needs: the running app holds
    #: the lake, or ``stonks serve`` could not start.
    BUSY = 3
    #: The assistant's answer waits for a yes or a choice (``stonks ask``).
    #: The console takes it, never this command.
    WAITING = 4
    #: ``stonks serve`` stopped so the launcher starts it again (the
    #: deployer's restart contract, ``autodeploy/contract.py``).
    RESTART = 75
    #: Stopped with Ctrl+C.
    INTERRUPTED = 130


def shell_actor_name() -> str:
    """``cli:<os user>``: who a shell command is audited under, or
    ``user:<id>`` of the admin named by ``--as``."""
    import getpass

    if _acting is not None:
        return shell_actor()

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


@contextmanager
def universe_service() -> Iterator[tuple[AppContext, UniverseService]]:
    """The universes service for one command, on a migrated lake and state.
    Its short writes go through a job runner of their own, as in the app."""
    from stonks.app.jobs import JobRunner, JobStore
    from stonks.app.universes import UniverseService

    context = shell_context(migrate_lake=True)
    runner = JobRunner(JobStore(context.settings.state.path), max_workers=1)
    try:
        yield context, UniverseService(context, runner)
    finally:
        runner.shutdown()


#: A shell run over this many names waits for this much free memory first.
BIG_RUN_NAMES = 1000
BIG_RUN_FREE_GB = 4.0


def wait_for_memory(
    n_names: int,
    *,
    free: Callable[[], int | None] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> None:
    """Hold a big run in the shell until the PC has
    :data:`BIG_RUN_FREE_GB` free (owner LEAD8), as the app's job queue does.
    An unknown amount of memory never holds it."""
    import time

    from stonks.memory import GB, free_ram_bytes

    if n_names <= BIG_RUN_NAMES:
        return
    probe, wait, said = free or free_ram_bytes, sleep or time.sleep, False
    while (now := probe()) is not None and now < BIG_RUN_FREE_GB * GB:
        if not said:
            console.print(
                f"{n_names:,} names need {BIG_RUN_FREE_GB:g} GB of free memory, "
                f"{now / GB:.1f} GB is free now. Waiting, Ctrl+C stops it"
            )
            said = True
        wait(15.0)


def call[T](fn: Callable[[], T], *, hint: str | None = None) -> T:
    """Run a service call. A refusal becomes a usage error with its text, so
    the same refusal ends with the same code in every command, and while
    the running app takes the work (REQ-API-CLI-18). A refusal that names
    failing checks lists them first, then ``hint``: what to do about them.

    Covers ``AppError`` (and so ``PermissionDenied``), a pydantic
    validation error (its first message) and a plain ``ValueError``.
    Anything else is a bug and keeps its traceback."""
    from pydantic import ValidationError as PydanticValidationError

    from stonks.app.errors import AppError
    from stonks.auth.errors import PermissionDenied

    try:
        return fn()
    except (AppError, PermissionDenied) as exc:
        failures = getattr(exc, "failures", None)
        for line in failures or ():
            err_console.print(f"  - {line}", markup=False)
        if hint and failures is not None:
            err_console.print(hint, markup=False)
        raise typer.BadParameter(str(exc)) from None
    except PydanticValidationError as exc:
        # a subclass of ValueError, so it comes first
        raise typer.BadParameter(exc.errors()[0]["msg"]) from None
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None


def app_client(
    server: str | None,
    connect: Callable[[str, str], Any] | None = None,
    *,
    whose: str = "an admin's",
) -> Any:
    """A client of the running app at ``server``, else the URL the
    environment or the settings name. It carries ``STONKS_CLI_TOKEN`` and
    exits with 2 when there is none. ``connect`` makes another client.
    ``whose`` says who the token belongs to, for commands anybody runs."""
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
            f"STONKS_CLI_TOKEN is not set: the app needs {whose} personal API token", err=True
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


#: The reason of a change typed without one: a script must not stop on it
#: (as a restore, REQ-OPS-XC-8), and the row says nobody gave any.
NO_REASON = "none given (typed at the shell)"
_shell_reason: str | None = None


def set_shell_reason(reason: str | None) -> None:
    """Why the running command changes data (``stonks ingest --reason``)."""
    global _shell_reason
    _shell_reason = (reason or "").strip()[:500] or None


def shell_reason() -> str:
    return _shell_reason or NO_REASON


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


#: A ticker as any source writes it: ``AAPL.US``, ``BTC-USD.CC``, ``^GSPC``,
#: ``GC=F``, ``M&M.NSE``. It only keeps typing mistakes out.
_TICKER = re.compile(r"[A-Za-z0-9^][A-Za-z0-9.\-_^=&$+/]{0,39}")


def check_tickers(value: str | None) -> str | None:
    """Option callback for a comma-separated ticker list. A list that names
    none, or an entry that is no ticker, is a usage error. An empty list
    must never read as "not given", which would widen the command to the
    whole universe."""
    if value is None:
        return None
    names = split_csv(value)
    if not names:
        raise typer.BadParameter("name at least one ticker, e.g. AAPL.US")
    bad = [name for name in names if not _TICKER.fullmatch(name)]
    if bad:
        raise typer.BadParameter(f"not a ticker: {', '.join(repr(b) for b in bad)}")
    return value


def json_object(value: str | None) -> str | None:
    """Option callback for a JSON object. Returns the text unchanged."""
    import json

    if value is None:
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"not valid JSON ({exc})") from None
    if not isinstance(parsed, dict):
        raise typer.BadParameter("must be a JSON object")
    return value


def bar_interval(value: str) -> str:
    """Option callback for a bar interval (``1d``, ``4h``, ``5m``)."""
    from stonks.core.interval import Interval

    try:
        Interval.parse(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    return value


# ---- output ---------------------------------------------------------------------------


class ShellConsole:
    """Rich output on stdout or stderr. A fresh console per call, so the
    stream, its width and ``NO_COLOR`` are read when a command prints."""

    def __init__(self, *, stderr: bool = False) -> None:
        self._stderr = stderr

    def print(self, *args: Any, **kwargs: Any) -> None:
        from rich.console import Console

        Console(stderr=self._stderr).print(*args, **kwargs)


#: What a command was asked for: tables, values, the result sentence.
console = ShellConsole()
#: Refusals, errors, warnings about the command itself and progress.
err_console = ShellConsole(stderr=True)

#: ``--json`` of a list or show command.
JSON_FLAG = typer.Option(False, "--json", help="print JSON to stdout, and nothing else there")


def print_json(data: Any) -> None:
    """``data`` (models, dataclasses, dates, plain values) as JSON on
    stdout: plain text with no color and no wrapping, NaN as ``null``."""
    import json

    from stonks.app.serialize import to_jsonable

    typer.echo(json.dumps(to_jsonable(data), indent=2, allow_nan=False))


# ---- questions ----------------------------------------------------------------------


def interactive() -> bool:
    """True when a person sits at the terminal (stdin is a TTY)."""
    return sys.stdin is not None and sys.stdin.isatty()


def confirm(question: str, *, yes: bool) -> None:
    """Ask a yes or no question. ``--yes`` answers it. Without a terminal it
    is a usage error, and a "no" aborts."""
    if yes:
        return
    if not interactive():
        raise typer.BadParameter("this asks before it goes on, and no one is here: add --yes")
    from stonks.cli_progress import quiet

    with quiet():
        agreed = typer.confirm(question, err=True)
    if not agreed:
        raise typer.Abort()


def typed_phrase(prompt: str, *, unchanged: str) -> str:
    """The words a person types for a real-money or trading action. No
    option answers it (REQ-API-CLI-8), so without a terminal it is a usage
    error. ``unchanged`` says what did not happen."""
    if not interactive():
        raise typer.BadParameter(f"this needs words typed at a terminal; {unchanged}")
    from stonks.cli_progress import quiet

    with quiet():
        return typer.prompt(prompt, err=True)
