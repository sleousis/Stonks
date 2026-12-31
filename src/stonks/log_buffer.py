"""The last log lines of this process, kept in memory (REQ-OPS-OBS-8).

:func:`stonks.logging.configure_logging` hands every written line to
:data:`LOG_BUFFER`, so an admin can read them in the console with no shell
and no log file. Nothing is written anywhere and a restart starts empty.

The lines are kept as they were written. Whoever shows them must redact
them first (:mod:`stonks.app.log_view` does).
"""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import count
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK

__all__ = ["LOG_BUFFER", "BufferHandler", "LogBuffer", "keep_line"]

#: How many lines of any level are kept.
MAX_LINES = 5000
#: Warnings and errors are also kept on their own, so a busy hour of
#: request lines never pushes the one that matters out.
MAX_PROBLEMS = 1000
#: A longer line is cut when stored, so the buffer's size stays bounded.
MAX_CHARS = 16_000

_PROBLEMS = frozenset({"warn", "warning", "error", "exception", "critical", "fatal"})


class LogBuffer:
    """A bounded, thread-safe list of written lines, oldest first."""

    def __init__(self, max_lines: int = MAX_LINES, max_problems: int = MAX_PROBLEMS) -> None:
        self._lines: deque[tuple[int, str]] = deque(maxlen=max_lines)
        self._problems: deque[tuple[int, str]] = deque(maxlen=max_problems)
        self._seq = count(1)
        self._lock = threading.Lock()
        self.started_at = SYSTEM_CLOCK.now()

    def add(self, line: str, level: str) -> None:
        with self._lock:
            row = (next(self._seq), line[:MAX_CHARS])
            self._lines.append(row)
            if level.lower() in _PROBLEMS:
                self._problems.append(row)

    def snapshot(self) -> list[tuple[int, str]]:
        """``(number, line)`` for every kept line, oldest first. The number
        only grows, so it names a line for as long as the process runs."""
        with self._lock:
            return sorted({**dict(self._problems), **dict(self._lines)}.items())

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
            self._problems.clear()


#: The one buffer of this process.
LOG_BUFFER = LogBuffer()


def keep_line(_logger: Any, method: str, rendered: Any) -> Any:
    """The last structlog processor: keep the rendered line, pass it on."""
    LOG_BUFFER.add(str(rendered), method)
    return rendered


class BufferHandler(logging.Handler):
    """Keeps warnings and errors of libraries that log with the standard
    library (uvicorn, a vendor client) in the same JSON shape."""

    def __init__(self, scrub: Callable[[str], str]) -> None:
        super().__init__(logging.WARNING)
        self._scrub = scrub

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = record.levelname.lower()
            line = {
                "event": self._scrub(record.getMessage()),
                "logger": record.name,
                "level": level,
                "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            }
            if record.exc_info:
                line["exception"] = self._scrub(
                    logging.Formatter().formatException(record.exc_info)
                )
            LOG_BUFFER.add(json.dumps(line), level)
        except Exception:
            self.handleError(record)
