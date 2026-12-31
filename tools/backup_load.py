"""Time a server backup while the health and order pages are read
(REQ-OPS-PERF-8, REQ-OPS-PERF-10, docs/capacity.md).

    uv run python -m tools.backup_load --url http://127.0.0.1:8001 --token $STONKS_API_TOKEN

For the owner, on the PC that holds the full lake. It asks the running app
for a normal backup (``POST /api/backups``, an admin token), reads
``GET /api/health`` and ``GET /api/orders`` for as long as the backup takes,
and prints one table for ``docs/capacity.md``. It opens no data file itself.

The budgets are the requirement: the backup within one hour, both pages at
p95 under 500 ms with no failed read. A number over its budget is printed as
such and the command exits 1. Nothing is stopped or changed by that. Ctrl+C
stops the reading, the backup itself goes on in the app.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from tools.api_load import bearer, percentile

BACKUP_SECONDS = 3600.0
PAGE_P95_MS = 500.0
PATHS: tuple[str, ...] = ("/api/health", "/api/orders?limit=50")
ENDED = frozenset({"succeeded", "failed", "cancelled", "interrupted"})

#: ``call(method, path)`` returns the decoded JSON answer, or raises.
Call = Callable[[str, str], Any]


@dataclass(frozen=True)
class PageTimes:
    path: str
    reads: int
    failed: int
    p95_ms: float


@dataclass(frozen=True)
class BackupLoad:
    status: str
    seconds: float
    pages: list[PageTimes]
    #: Size of the new backup, None when the list does not show it.
    size_bytes: int | None = None

    def problems(self) -> list[str]:
        """One plain sentence per budget that was missed."""
        out: list[str] = []
        if self.status != "succeeded":
            out.append(f"the backup ended as {self.status}, so its time says nothing")
        if self.seconds > BACKUP_SECONDS:
            out.append(f"the backup took {self.seconds / 60:.0f} minutes, the budget is 60")
        for page in self.pages:
            if page.failed:
                out.append(f"{page.path}: {page.failed} reads failed")
            if not page.reads:
                out.append(f"{page.path}: no read finished")
            elif page.p95_ms > PAGE_P95_MS:
                out.append(f"{page.path}: p95 {page.p95_ms:.0f} ms, the budget is 500 ms")
        return out

    def markdown(self, day: date) -> str:
        size = "unknown" if self.size_bytes is None else f"{self.size_bytes / 1e9:.1f} GB"
        rows = [
            f"Measured on {day.isoformat()} with `python -m tools.backup_load`.",
            "",
            "| What | Result | Budget |",
            "|------|--------|--------|",
            f"| Backup size | {size} | |",
            f"| Backup time | {self.seconds / 60:.1f} min ({self.status}) | 60 min |",
        ]
        rows += [
            f"| `{p.path}` during the backup | p95 {p.p95_ms:.0f} ms, "
            f"{p.reads} reads, {p.failed} failed | p95 500 ms |"
            for p in self.pages
        ]
        return "\n".join(rows)


def http_call(base_url: str, token: str | None, timeout: float = 30.0) -> Call:
    def call(method: str, path: str) -> Any:
        request = urllib.request.Request(
            base_url.rstrip("/") + path,
            method=method,
            headers={**bearer(token), "Content-Type": "application/json"},
            data=b"" if method == "POST" else None,
        )
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return json.loads(answer.read() or b"null")

    return call


def _reader(call: Call, path: str, stop: threading.Event, pause: float, out: list[float | None]):
    """Read ``path`` until ``stop``. A failed read is ``None``, never dropped."""
    while True:
        begun = time.perf_counter()
        try:
            call("GET", path)
            out.append((time.perf_counter() - begun) * 1000)
        except (OSError, ValueError):
            out.append(None)
        if stop.wait(pause):
            return


def measure(call: Call, *, poll_seconds: float = 2.0, pause_seconds: float = 0.25) -> BackupLoad:
    """Start one backup and read the pages until it has ended."""
    job_id = call("POST", "/api/backups")["id"]
    begun = time.perf_counter()
    stop = threading.Event()
    times: dict[str, list[float | None]] = {path: [] for path in PATHS}
    readers = [
        threading.Thread(target=_reader, args=(call, p, stop, pause_seconds, times[p]), daemon=True)
        for p in PATHS
    ]
    for reader in readers:
        reader.start()
    status = "unknown"
    try:
        while status not in ENDED:
            time.sleep(poll_seconds)
            try:
                status = str(call("GET", f"/api/jobs/{job_id}")["status"])
            except (OSError, ValueError):
                continue  # a slow answer is what the readers count
        seconds = time.perf_counter() - begun
    finally:
        stop.set()
    for reader in readers:
        reader.join(timeout=35)
    pages: list[PageTimes] = []
    for path, seen in times.items():
        good = [ms for ms in seen if ms is not None]
        pages.append(PageTimes(path, len(good), len(seen) - len(good), percentile(good, 0.95)))
    return BackupLoad(status, seconds, pages, _newest_size(call) if status == "succeeded" else None)


def _newest_size(call: Call) -> int | None:
    try:
        items = call("GET", "/api/backups?limit=50")["items"]
        return int(max(items, key=lambda b: b["created_at"])["size_bytes"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.backup_load", description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--token", default=None, help="an admin's API token")
    args = parser.parse_args(argv)
    result = measure(http_call(args.url, args.token))
    print(result.markdown(datetime.now(UTC).date()))
    problems = result.problems()
    for problem in problems:
        print(f"OVER BUDGET: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
