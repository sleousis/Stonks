"""The token a client of the running app sends (the CLI's ``--server``
commands, the scheduler's ``api`` backend).

A personal API token (``stk_...``) in the client's own variable wins:
``STONKS_CLI_TOKEN`` for the shell, ``STONKS_SCHEDULER_TOKEN`` for the
scheduler. The shared ``STONKS_API_TOKEN`` is the fallback until it is
removed at the next release (REQ-ACCT-TOK-10); using it logs a warning.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from stonks.logging import get_logger

CLI_TOKEN_ENV = "STONKS_CLI_TOKEN"
SCHEDULER_TOKEN_ENV = "STONKS_SCHEDULER_TOKEN"
LEGACY_TOKEN_ENV = "STONKS_API_TOKEN"

_log = get_logger("stonks.auth.client_token")


def client_token(env: Mapping[str, str] | None = None, *, own: str = CLI_TOKEN_ENV) -> str | None:
    """The client's own token, else the shared one (with a warning)."""
    values = os.environ if env is None else env
    token = (values.get(own) or "").strip()
    if token:
        return token
    legacy = (values.get(LEGACY_TOKEN_ENV) or "").strip()
    if not legacy:
        return None
    _log.warning(
        "auth.shared_token_fallback",
        hint=f"{LEGACY_TOKEN_ENV} stops working at the next release; "
        f"set {own} to a personal API token (stk_...)",
    )
    return legacy
