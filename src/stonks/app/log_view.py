"""The app's own log lines for admins, redacted (REQ-OPS-OBS-8).

Reads :data:`stonks.log_buffer.LOG_BUFFER`: what this process logged since
it started. Every line is redacted here, before it leaves the process:
values under a credential or email name, every configured secret, and
anything shaped like a token, an email address or a bot key.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal, get_args

from pydantic import BaseModel

from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.redact import REDACTED, redact
from stonks.log_buffer import LOG_BUFFER, LogBuffer

__all__ = ["MAX_LOG_LINES", "AppLogLine", "AppLogsView", "LogLevel", "LogViewService"]

MAX_LOG_LINES = 500

LogLevel = Literal["debug", "info", "warning", "error"]
_RANK: dict[str, int] = {name: i for i, name in enumerate(get_args(LogLevel))}
_LEVELS: dict[str, LogLevel] = {
    "debug": "debug",
    "info": "info",
    "warn": "warning",
    "warning": "warning",
    "error": "error",
    "exception": "error",
    "critical": "error",
    "fatal": "error",
}

#: The ids that tie the lines of one action together. The filter takes any.
ID_FIELDS = ("run_id", "tick_id", "job_id", "request_id")

#: A text value under such a name is never shown, whatever it looks like.
_PRIVATE_KEY = re.compile(
    r"token|secret|passw|pwd|api_?key|private_?key|authorization|cookie|csrf|otp"
    r"|recovery|e?mail|chat_id|display_name|phone",
    re.IGNORECASE,
)


class AppLogLine(BaseModel):
    #: Grows by one per line for as long as the app runs.
    number: int
    at: UtcDatetime | None = None
    level: LogLevel
    event: str
    #: The run, tick, job or request id the line belongs to.
    run_id: str | None = None
    #: Every other field of the line, as text.
    fields: dict[str, str]
    #: The traceback, when the line has one.
    exception: str | None = None


class AppLogsView(BaseModel):
    #: When the app started. It keeps its lines in memory, so none is older.
    since: UtcDatetime
    level: LogLevel | None = None
    run_id: str | None = None
    #: Newest first.
    lines: list[AppLogLine]


class LogViewService:
    def __init__(self, *, secrets: Callable[[], list[str]], buffer: LogBuffer = LOG_BUFFER) -> None:
        self._secrets = secrets
        self._buffer = buffer

    def read(
        self,
        principal: Principal,
        *,
        level: LogLevel | None = None,
        run_id: str | None = None,
        limit: int = MAX_LOG_LINES,
    ) -> AppLogsView:
        """The newest ``limit`` lines at ``level`` or above, only those of
        one run, tick, job or request when ``run_id`` is given."""
        require(principal, Permission.PLATFORM_READ)
        wanted = (run_id or "").strip() or None
        capped = min(max(limit, 1), MAX_LOG_LINES)
        # Longest first, so a secret that contains another goes whole.
        secrets = tuple(sorted(self._secrets(), key=len, reverse=True))
        lines: list[AppLogLine] = []
        for number, raw in reversed(self._buffer.snapshot()):
            data = _parse(raw)
            found = _LEVELS.get(str(data.get("level")).lower(), "info")
            if level is not None and _RANK[found] < _RANK[level]:
                continue
            if wanted is not None and wanted not in (data.get(k) for k in ID_FIELDS):
                continue
            lines.append(_shape(number, found, data, secrets))
            if len(lines) == capped:
                break
        return AppLogsView(since=self._buffer.started_at, level=level, run_id=wanted, lines=lines)


def _parse(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
    except ValueError:  # a line cut at the buffer's limit, or plain text
        return {"event": raw, "level": "info"}
    return data if isinstance(data, dict) else {"event": raw, "level": "info"}


def _clean(value: Any, secrets: tuple[str, ...], key: str = "") -> Any:
    if isinstance(value, dict):
        return {redact(str(k), secrets): _clean(v, secrets, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v, secrets, key) for v in value]
    if value is None or isinstance(value, bool):
        return value
    if _PRIVATE_KEY.search(key) and (isinstance(value, str) or "chat_id" in key):
        return REDACTED
    return redact(value, secrets) if isinstance(value, str) else value


def _shape(
    number: int, level: LogLevel, data: dict[str, Any], secrets: tuple[str, ...]
) -> AppLogLine:
    clean = _clean(data, secrets)
    clean.pop("level", None)
    at = clean.pop("timestamp", None)
    event = clean.pop("event", "")
    exception = clean.pop("exception", None)
    main = next((clean.pop(k) for k in ID_FIELDS if clean.get(k)), None)
    return AppLogLine(
        number=number,
        at=_time(at),
        level=level,
        event=_text(event),
        run_id=None if main is None else _text(main),
        fields={k: _text(v) for k, v in clean.items() if v is not None},
        exception=None if exception is None else _text(exception),
    )


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value)


def _time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None
