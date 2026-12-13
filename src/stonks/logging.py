"""Structured JSON logging via structlog."""

from __future__ import annotations

import logging
import sys
import uuid
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from typing import Any

import structlog

_CONFIGURED = False

#: HTTP client libraries log each request's full URL at INFO (and headers at
#: DEBUG). A URL can carry a vendor key in its query string, so these log at
#: WARNING and above whatever the app's level.
_QUIET_HTTP_LOGGERS = ("httpx", "httpx2", "httpcore", "urllib3")


def configure_logging(level: str = "INFO") -> None:
    global _CONFIGURED
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(level=numeric, stream=sys.stderr, format="%(message)s")
    for name in _QUIET_HTTP_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    structlog.configure(
        processors=_PROCESSORS,
        wrapper_class=structlog.make_filtering_bound_logger(numeric),
        cache_logger_on_first_use=True,
    )
    _CONFIGURED = True


def _redact_chat(logger: Any, method: str, event_dict: MutableMapping[str, Any]) -> Any:
    if event_dict.pop("_chat", False):
        from stonks.assistant.privacy import redact_event

        return redact_event(logger, method, event_dict)
    return event_dict


#: One list for every setup. A logger keeps the list it first logged with
#: (``cache_logger_on_first_use``), so a new list on a second setup would
#: leave the loggers already in use behind.
_PROCESSORS: list[Any] = [
    structlog.contextvars.merge_contextvars,
    structlog.processors.add_log_level,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    structlog.processors.StackInfoRenderer(),
    structlog.processors.format_exc_info,
    _redact_chat,
    structlog.processors.JSONRenderer(),
]


#: Loggers whose lines may carry chat content: it is redacted (CHAT-PRIV).
_CHAT_LOGGERS = ("stonks.assistant", "stonks.app.assistant")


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
