"""Reading a new password on the command line: from ``STONKS_AUTH_PASSWORD``
(for scripts) or prompted twice without echo. Never from argv, so it can't
land in shell history or the process list."""

from __future__ import annotations

import getpass
import os
import sys

from stonks.app.errors import AppError

PASSWORD_ENV = "STONKS_AUTH_PASSWORD"


class NoTerminalError(AppError):
    """A password has to be typed and nobody sits at a terminal."""


def at_terminal() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def read_new_password() -> str:
    from_env = os.environ.get(PASSWORD_ENV)
    if from_env:
        return from_env
    # getpass reads the console itself, so it would wait for ever in a
    # scheduled run (REQ-API-CLI-17).
    if not at_terminal():
        raise NoTerminalError(f"no terminal to type a password at: set {PASSWORD_ENV}")
    from stonks.cli_progress import quiet

    with quiet():
        first = getpass.getpass("New password: ")
        again = getpass.getpass("Repeat it: ")
    if again != first:
        raise AppError("the passwords differ")
    return first
