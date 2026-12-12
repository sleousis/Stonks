"""Structured JSON logging via structlog.

Every line, structlog's and the standard library's, passes the scrub: log
lines carry ids and counts, never passwords, tokens, emails, broker account
numbers, vendor keys or user content (REQ-API-OPS-9, REQ-QUAL-PRIV-5).
"""

from __future__ import annotations

import logging
import sys
import uuid
from collections.abc import Iterable, Iterator, MutableMapping
from contextlib import contextmanager
from typing import Any

import structlog

from stonks.core.redact import REDACTED, mask_account, redact

_CONFIGURED = False
#: The one processor list every logger shares. A reconfigure changes it in
#: place, so a logger cached on first use never skips the scrub.
_PROCESSORS: list[Any] = []
#: Configured secret values (vendor keys, tokens) scrubbed from every line.
_SECRETS: tuple[str, ...] = ()

#: HTTP client libraries log each request's full URL at INFO (and headers at
#: DEBUG). A URL can carry a vendor key in its query string, so these log at
#: WARNING and above whatever the app's level.
#: The websocket client logs the URL it opens (a vendor key in the query
#: string) at DEBUG.
_QUIET_HTTP_LOGGERS = ("httpx", "httpx2", "httpcore", "urllib3", "websockets")

#: Keys whose values are never logged: credentials, emails and user content
#: (review text, notes, CSV contents).
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "token",
        "secret",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "otp",
        "totp",
        "recovery_code",
        "recovery_codes",
        "private_key",
        "email",
        "iban",
        "review",
        "review_text",
        "note",
        "notes",
        "csv",
        "csv_text",
        "content",
    }
)
_SENSITIVE_SUFFIXES = ("_password", "_secret", "_token", "_api_key", "_email", "_note", "_notes")
#: Keys holding a broker account: logged masked, never in full (REQ-EXEC-X-12).
ACCOUNT_KEYS: frozenset[str] = frozenset(
    {"account", "account_id", "account_number", "account_no", "broker_account"}
)


def set_log_secrets(secrets: Iterable[str]) -> None:
    """Scrub these values (``stonks.config.configured_secrets``) from every line."""
    global _SECRETS
    _SECRETS = tuple(s for s in secrets if s and len(s) >= 4)


def scrub_text(text: str) -> str:
    return redact(text, _SECRETS)


def _sensitive(key: str) -> bool:
    k = key.lower()
    return k in SENSITIVE_KEYS or k.endswith(_SENSITIVE_SUFFIXES)


def _scrub_value(key: str, value: Any) -> Any:
    if value is None:
        return None
    if key and _sensitive(key):
        return REDACTED
    if key.lower() in ACCOUNT_KEYS and isinstance(value, str):
        return mask_account(value)
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {k: _scrub_value(str(k), v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, list | tuple):
        return [_scrub_value("", v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    return value


def scrub_event(_logger: Any, _method: str, event_dict: MutableMapping[str, Any]) -> Any:
    """structlog processor: credentials, emails, accounts and content out of
    every value, the event text included."""
    for key in list(event_dict.keys()):
        event_dict[key] = _scrub_value("" if key == "event" else key, event_dict[key])
    return event_dict


class ScrubFilter(logging.Filter):
    """The same scrub for standard library records (uvicorn, libraries)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = scrub_text(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(scrub_text(a) if isinstance(a, str) else a for a in record.args)
        return True


def configure_logging(level: str = "INFO", *, secrets: Iterable[str] | None = None) -> None:
    global _CONFIGURED
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(level=numeric, stream=sys.stderr, format="%(message)s")
    for name in _QUIET_HTTP_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, ScrubFilter) for f in handler.filters):
            handler.addFilter(ScrubFilter())
    if secrets is not None:
        set_log_secrets(secrets)

    _PROCESSORS[:] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        _redact_chat,
        scrub_event,
        structlog.processors.JSONRenderer(),
    ]
    structlog.configure(
        processors=_PROCESSORS,
        wrapper_class=structlog.make_filtering_bound_logger(numeric),
        cache_logger_on_first_use=True,
    )
    _CONFIGURED = True


def privacy_processors() -> list[Any]:
    """The processors that keep content and secrets out of a line, for tests
    that capture events (``structlog.testing.capture_logs(processors=...)``)."""
    return [structlog.processors.format_exc_info, _redact_chat, scrub_event]


#: Loggers whose lines may carry chat content: it is redacted (CHAT-PRIV).
_CHAT_LOGGERS = ("stonks.assistant", "stonks.app.assistant")


def _redact_chat(logger: Any, method: str, event_dict: MutableMapping[str, Any]) -> Any:
    if event_dict.pop("_chat", False):
        from stonks.assistant.privacy import redact_event

        return redact_event(logger, method, event_dict)
    return event_dict


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    if not _CONFIGURED:
        configure_logging()
    logger = structlog.get_logger(name)
    if name.startswith(_CHAT_LOGGERS):
        return logger.bind(_chat=True)
    return logger


@contextmanager
def log_context(**values: Any) -> Iterator[None]:
    """Add ``values`` (a ``tick_id``, a ``run_id``) to every log line
    written inside, from any module's logger, so the lines of one action
    correlate (REQ-PORT-CC-5). A value already bound outside is kept, and
    the previous context comes back on exit."""
    current = structlog.contextvars.get_contextvars()
    fresh = {k: v for k, v in values.items() if k not in current}
    with structlog.contextvars.bound_contextvars(**fresh):
        yield


def new_run_id(prefix: str) -> str:
    """A short unique id for one action's log lines, such as ``halt_1a2b...``."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"
