"""The token a client of the running app sends (the CLI's ``--server``
commands, the scheduler's ``api`` backend).

A personal API token (``stk_...``) in the client's own variable wins:
``STONKS_CLI_TOKEN`` for the shell, ``STONKS_SCHEDULER_TOKEN`` for the
scheduler. The shared ``STONKS_API_TOKEN`` is the fallback until it is
removed at the next release (REQ-ACCT-TOK-10); the app logs it and marks
every answer to it deprecated. Nothing is logged here: CLI output such as
``--json`` must stay clean.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

CLI_TOKEN_ENV = "STONKS_CLI_TOKEN"
SCHEDULER_TOKEN_ENV = "STONKS_SCHEDULER_TOKEN"
LEGACY_TOKEN_ENV = "STONKS_API_TOKEN"


def client_token(env: Mapping[str, str] | None = None, *, own: str = CLI_TOKEN_ENV) -> str | None:
    """The client's own token, else the shared one."""
    values = os.environ if env is None else env
    token = (values.get(own) or "").strip()
    if token:
        return token
    legacy = (values.get(LEGACY_TOKEN_ENV) or "").strip()
    return legacy or None
