"""CLI writes through the running app (REQ-API-CLI-10).

DuckDB lets one process write a lake file. While ``stonks serve`` holds it,
a write command hands its work to the app's own route instead of failing.
Long work becomes a job and the command prints the job id to follow on the
console's Jobs page. Short work answers at once.

A command gets this with :func:`through_app`, which names the step to run
when the lake is held, or by catching ``LakeLocked`` itself and opening
:class:`RunningApp`. The steps are in :mod:`stonks.cli_app_writes`.

The app's URL: ``STONKS_API_URL``, ``[scheduler].api_url`` or
``[mcp].api_url``. The token: ``STONKS_CLI_TOKEN`` (a personal token),
else the shared ``STONKS_API_TOKEN`` until it is removed. The app acts as
the token's owner and checks their permissions, so a command that names
``--user`` is not sent.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Callable
from typing import Any, NoReturn

import click
import typer
from rich.console import Console

from stonks.cli_common import ExitCode

console = Console()

#: Seconds to wait for a route that answers with its result. A job route
#: answers at once.
ANSWER_TIMEOUT = 300.0


def app_url(settings: Any) -> str:
    from stonks.scheduling.config import resolved_api_url

    return resolved_api_url(settings.scheduler, os.environ) or settings.mcp.api_url


def _stop(message: str, code: int) -> NoReturn:
    console.print(message, style="red", markup=False)
    raise typer.Exit(code=code)


class RunningApp:
    """The app that holds the lake, for one command. Use it as a context
    manager. A refusal prints one sentence and exits with 2, an app that
    cannot be reached with 3."""

    def __init__(self, settings: Any) -> None:
        from stonks.auth.client_token import client_token
        from stonks.scheduling import api_client

        self.settings = settings
        token = client_token()
        if token is None:
            _stop(
                "the lake is open in the running app; set STONKS_CLI_TOKEN to a personal API "
                "token so this command can send the work to the app",
                ExitCode.USAGE,
            )
        try:
            self._client = api_client.SchedulerApiClient(
                app_url(settings), token=token, timeout=ANSWER_TIMEOUT
            )
        except ValueError as exc:
            _stop(str(exc), ExitCode.USAGE)

    def __enter__(self) -> RunningApp:
        return self

    def __exit__(self, *exc: object) -> None:
        self._client.close()

    def _answer(self, what: str, call: Callable[[], Any]) -> Any:
        from stonks.scheduling.api_client import SchedulerApiError, SchedulerApiUnavailableError

        try:
            return call()
        except SchedulerApiUnavailableError as exc:
            _stop(
                f"the lake is held, and the app gave no answer about the {what}: {exc}. "
                "It may still have taken it, so look in the console before you try again",
                ExitCode.BUSY,
            )
        except SchedulerApiError as exc:
            _stop(f"the app refused the {what}: {exc}", ExitCode.USAGE)

    def get(self, path: str, *, what: str) -> Any:
        return self._answer(what, lambda: self._client.get(path))

    def post(self, path: str, body: dict[str, Any] | None = None, *, what: str) -> Any:
        return self._answer(what, lambda: self._client.post(path, body or {}))

    def put(self, path: str, body: dict[str, Any], *, what: str) -> Any:
        return self._answer(what, lambda: self._client.put(path, body))

    def delete(self, path: str, *, what: str) -> Any:
        return self._answer(what, lambda: self._client.delete(path))

    def job(self, path: str, body: dict[str, Any] | None = None, *, what: str) -> dict[str, Any]:
        """POST to a job route and print the job to follow."""
        view = self.post(path, body, what=what)
        view = view if isinstance(view, dict) else {}
        job_id = view.get("id") or view.get("job_id")
        self.say(
            f"the app holds the lake, so it runs the {what} as job {job_id}; "
            f"follow it on the Jobs page or with GET /api/jobs/{job_id}"
        )
        return view

    def done(self, sentence: str) -> None:
        """Say what the app did, for a route that answers with its result."""
        self.say(f"the app holds the lake, so it did this: {sentence}")

    def say(self, sentence: str) -> None:
        console.print(sentence, markup=False)

    def refuse(self, why: str) -> NoReturn:
        """The app has no route for this form of the command."""
        _stop(f"the lake is open in the running app, and {why}", ExitCode.BUSY)


def _audit_local(action: str, command: Callable[..., Any], options: dict[str, Any]) -> None:
    """The ``audit_log`` row of a data change this process made itself
    (REQ-QUAL-LIFT-2): the OS user, the command, its options and the reason."""
    from stonks import cli
    from stonks.cli_common import audit_shell, shell_reason

    details = {k: str(v)[:200] for k, v in options.items() if v is not None}
    details["reason"] = shell_reason()
    name = command.__name__
    audit_shell(cli._settings().state.path, action, "command", name, details)


def through_app(
    step: Callable[..., None], *, audit: str | None = None
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Run ``step(app, **options)`` with the command's own options when the
    command finds the lake held by the running app.

    ``audit``: the action of the ``audit_log`` row to write when the work ran
    here. Work the app does has the app's own row. A command refused for its
    options changed nothing and gets none.

    The command opens the lake before it writes anything, so nothing is
    done twice: either all of it runs here, or all of it runs in the app."""

    def wrap(command: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(command)
        def run(*args: Any, **options: Any) -> Any:
            from stonks.store.lake import LakeLocked

            try:
                result = command(*args, **options)
            except LakeLocked:
                pass
            except typer.Exit as exc:
                if audit and exc.exit_code not in (ExitCode.USAGE, ExitCode.BUSY):
                    _audit_local(audit, command, options)
                raise
            except click.ClickException:
                raise
            except Exception:
                if audit:
                    _audit_local(audit, command, options)
                raise
            else:
                if audit:
                    _audit_local(audit, command, options)
                return result
            from stonks import cli

            with RunningApp(cli._settings()) as app:
                if options.pop("user", None) is not None:
                    app.refuse(
                        "it acts as the owner of STONKS_CLI_TOKEN: leave --user out, and set "
                        "that person's own token"
                    )
                step(app, **options)
            return None

        return run

    return wrap
