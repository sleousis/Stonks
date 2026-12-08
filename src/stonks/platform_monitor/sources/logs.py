"""Native log files, read only: ERROR and WARNING counts over a window and
a redacted tail kept in memory (never written anywhere).

Each pass opens the file, reads what was added and closes it again, so the
monitor never holds a handle that would stop the app rotating its log. A
new file starts at its last ``log_initial_read_kb``: a 1 GB log is never
read whole. A file that shrank was rotated and is read from its start."""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.redact import redact
from stonks.platform_monitor.sources.base import ResourceSource

__all__ = ["LogsSource", "line_level"]

#: The most read from one file in one pass; past it the reader skips ahead.
MAX_READ_BYTES = 1024 * 1024

_LEVEL_RE = re.compile(r"\b(CRITICAL|FATAL|ERROR|WARNING|WARN)\b")
_LEVELS = {"critical": "error", "fatal": "error", "error": "error", "exception": "error",
           "warning": "warning", "warn": "warning"}  # fmt: skip


def line_level(line: str) -> str | None:
    """``error``, ``warning`` or ``None`` for one log line: the structlog
    JSON ``level`` field, else a level word in plain text."""
    text = line.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            level = data.get("level") or data.get("levelname")
            return _LEVELS.get(str(level).lower()) if level else None
    match = _LEVEL_RE.search(text)
    return _LEVELS.get(match.group(1).lower()) if match else None


@dataclass
class _Tail:
    offset: int | None = None
    lines: deque[str] = field(default_factory=deque)
    hits: deque[tuple[float, str]] = field(default_factory=deque)
    readable: bool = False


class LogsSource(ResourceSource):
    key = "logs"

    def __init__(self, settings: Any) -> None:
        super().__init__(settings)
        self._tails: dict[str, _Tail] = {
            f.name: _Tail(lines=deque(maxlen=settings.log_tail_lines)) for f in settings.log_files
        }

    @classmethod
    def enabled(cls, settings: Any) -> bool:
        return bool(settings.log_files)

    def every_seconds(self) -> float:
        return self.settings.logs_every_seconds

    def collect(self, now: float) -> SourceReading:
        metrics: dict[str, float] = {}
        files: list[dict[str, Any]] = []
        window = self.settings.log_window_seconds
        for spec in self.settings.log_files:
            tail = self._tails[spec.name]
            tail.readable = self._read(spec.path, tail, now)
            while tail.hits and tail.hits[0][0] < now - window:
                tail.hits.popleft()
            errors = sum(1 for _, level in tail.hits if level == "error")
            warnings = sum(1 for _, level in tail.hits if level == "warning")
            metrics[f"logs.{spec.name}.errors"] = float(errors)
            metrics[f"logs.{spec.name}.warnings"] = float(warnings)
            files.append(
                {
                    "name": spec.name,
                    "readable": tail.readable,
                    "errors": errors,
                    "warnings": warnings,
                }
            )
        return SourceReading(
            source=self.key, measured_at=now, metrics=metrics, detail={"files": files}
        )

    def tail(self, name: str, level: str | None = None, limit: int | None = None) -> list[str]:
        """The redacted last lines of one file, optionally one level only."""
        tail = self._tails.get(name)
        if tail is None:
            return []
        lines = list(tail.lines)
        if level is not None:
            lines = [line for line in lines if line_level(line) == level]
        return lines[-limit:] if limit else lines

    def _read(self, path: Any, tail: _Tail, now: float) -> bool:
        try:
            with open(path, "rb") as handle:
                size = handle.seek(0, 2)
                if tail.offset is None:
                    start = max(0, size - self.settings.log_initial_read_kb * 1024)
                elif size < tail.offset:
                    start = 0  # rotated
                else:
                    start = tail.offset
                if size - start > MAX_READ_BYTES:
                    start = size - MAX_READ_BYTES
                skip_partial = start > 0 and start != tail.offset
                handle.seek(start)
                data = handle.read(size - start)
        except OSError:
            return False
        # Keep an unfinished last line for the next pass.
        cut = data.rfind(b"\n")
        tail.offset = start + (cut + 1 if cut >= 0 else 0)
        complete = data[:cut].decode("utf-8", errors="replace") if cut >= 0 else ""
        lines = complete.split("\n") if complete else []
        if skip_partial and lines:
            lines = lines[1:]
        for raw in lines:
            line = raw.rstrip("\r")
            if not line.strip():
                continue
            level = line_level(line)
            if level is not None:
                tail.hits.append((now, level))
            tail.lines.append(redact(line[:2000]))
        return True
