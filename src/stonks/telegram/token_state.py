"""Whether Telegram refused this install's bot token (REQ-NOTIF-TG-14).

A ``401`` from the Bot API means the token itself is wrong or revoked, so
every later send would fail the same way. The first one marks the token as
refused in ``telegram_bot_state`` and raises one system alert to admins.
While the mark matches the token in the environment, the channel has no
targets, the link screen says Telegram is unavailable and health warns.
A new token has a new fingerprint, so it is tried again at once. When the
poll loop gets an answer with the same token again, the refusal was
Telegram's own trouble and :func:`clear_refused` drops the mark.

Only a short hash of the token is stored, never the token.
"""

from __future__ import annotations

import hashlib
from datetime import datetime

from stonks.logging import get_logger
from stonks.store.state import SqliteState
from stonks.telegram.settings import bot_token

_log = get_logger("stonks.telegram.token_state")

_KEY = "token_refused"
#: The HTTP status Telegram answers for a wrong or revoked bot token.
REFUSED_STATUS = 401


def fingerprint(token: str) -> str:
    """A short, one-way name for ``token``: enough to tell tokens apart."""
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def token_refused(state: SqliteState, token: str | None = None) -> bool:
    """Whether Telegram refused ``token`` (default: the environment's)."""
    token = token if token is not None else bot_token()
    if token is None:
        return False
    rows = state.sql("SELECT value FROM telegram_bot_state WHERE key = ?", [_KEY])
    return bool(rows) and rows[0]["value"] == fingerprint(token)


def mark_refused(state: SqliteState, *, now: datetime, token: str | None = None) -> bool:
    """Record that Telegram refused the token, and tell admins the first
    time. Returns whether this call made the mark (``False``: already
    marked, or no token)."""
    token = token if token is not None else bot_token()
    if token is None or token_refused(state, token):
        return False
    mark = fingerprint(token)
    state.execute(
        "INSERT INTO telegram_bot_state (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        [_KEY, mark],
    )
    _log.error("telegram.token_refused", at=now.isoformat(timespec="seconds"))
    _alert_admins(state, mark, now)
    return True


def clear_refused(state: SqliteState, token: str | None = None) -> bool:
    """Telegram answered with ``token``, so a mark on it no longer holds.
    Returns whether there was one."""
    token = token if token is not None else bot_token()
    if token is None or not token_refused(state, token):
        return False
    state.execute("DELETE FROM telegram_bot_state WHERE key = ?", [_KEY])
    _log.info("telegram.token_accepted_again")
    return True


def _alert_admins(state: SqliteState, mark: str, now: datetime) -> None:
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    event = Event(
        category="system",
        level="error",
        urgency="high",
        title="Telegram refused the bot token",
        body=(
            "Telegram says the bot token is wrong or was revoked, so nothing is sent there."
            " Put a working token in STONKS_TELEGRAM_BOT_TOKEN and restart the server."
        ),
        audience=Audience.admins(),
        deep_link="/health",
        # One alert per refused token and day, however many senders see it.
        dedupe_key=f"telegram:token_refused:{mark}:{now.date().isoformat()}",
    )
    try:
        configured_router(state).publish(event)
    except Exception as exc:  # the mark matters more than the alert
        _log.error("telegram.token_refused_alert_failed", error_type=type(exc).__name__)
