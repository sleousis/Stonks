"""``history.jsonl``: one append-only record per deploy attempt
(REQ-OPS-CD-25), readable while the app is down."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from pathlib import Path

from stonks.autodeploy.contract import HISTORY_FILE, HistoryRecord, ReleasePointer
from stonks.autodeploy.files import append_line, read_lines


def left_by_rollback(
    current: ReleasePointer, previous: ReleasePointer, newest_first: Iterable[HistoryRecord]
) -> bool:
    """Whether ``previous`` is the release the last rollback left: rolling
    back once more would start the bad release again (REQ-OPS-CD-27)."""
    for record in newest_first:
        if record.kind == "restart" or record.result not in ("deployed", "rolled_back"):
            continue
        return (
            record.kind == "rollback"
            and record.sha == current.sha
            and record.from_sha == previous.sha
        )
    return False


def left_by_rollback_reason(previous: ReleasePointer) -> str:
    return (
        f"The previous version {previous.sha[:7]} is the one the last rollback left, so rolling"
        " back would start it again. To install it again on purpose, run on the PC:"
        " stonks-deploy deploy-now --sha with its full commit id."
    )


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
