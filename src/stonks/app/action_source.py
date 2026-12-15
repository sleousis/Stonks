"""Where an action came from, in the words the console shows (REQ-UX-XAREA-3).

An action taken outside the console (a Telegram command, the shell, an API
token, the assistant) shows its source next to the change: "Trading stopped
in Telegram", "Approved in Telegram". The audit row's credential kind (a
:data:`stonks.auth.principal.Via`) says where it came from.
"""

from __future__ import annotations

from typing import Literal

ActionSource = Literal["console", "telegram", "cli", "api", "assistant", "system"]

#: A credential kind (``audit_log.credential_kind``, ``Principal.via``) as a source.
VIA_SOURCE: dict[str, ActionSource] = {
    "session": "console",
    "telegram": "telegram",
    "token": "api",
    "legacy": "api",
    "cli": "cli",
    "assistant": "assistant",
    "scheduler": "system",
}


def via_source(kind: str | None) -> ActionSource | None:
    """The source for a credential kind, or None when it is not known."""
    return VIA_SOURCE.get(kind or "")
