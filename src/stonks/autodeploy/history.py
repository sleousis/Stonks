"""``history.jsonl``: one append-only record per deploy attempt
(REQ-OPS-CD-25), readable while the app is down."""

from __future__ import annotations

from collections import deque
from pathlib import Path

from stonks.autodeploy.contract import HISTORY_FILE, HistoryRecord
from stonks.autodeploy.files import append_line, read_lines


class History:
    def __init__(self, home: Path) -> None:
        self.path = home / HISTORY_FILE

    def append(self, record: HistoryRecord) -> None:
        append_line(self.path, record)

    def recent(self, count: int = 50) -> list[HistoryRecord]:
        """The last ``count`` records, newest first."""
        tail: deque[HistoryRecord] = deque(read_lines(self.path, HistoryRecord), maxlen=count)
        return list(reversed(tail))

    def has(self, sha: str, result: str) -> bool:
        return any(
            r.sha == sha and r.result == result for r in read_lines(self.path, HistoryRecord)
        )
