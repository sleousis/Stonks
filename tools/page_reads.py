"""Time the API reads behind a console page and compare the 95th percentile
with a budget (REQ-ADV-XC-9).

    uv run python -m tools.page_reads --page options --token $STONKS_API_TOKEN
    uv run python -m tools.page_reads --page engine --times 40 --json

Run it on the home PC, against the app with the full lake: a small test lake
answers fast whatever the code does. It asks for each read in turn, as one
phone does, so the numbers are the reads' own time and not a load test
(``tools/api_load.py`` is that). It only reads. A read over its budget is a
``warning:`` line and never an error (owner decision ADV12): the exit code is
1 only when a read failed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass

from tools.api_load import percentile

#: The budget of every read here, at the 95th percentile.
BUDGET_MS = 500.0

#: Page -> the reads it makes. ``{underlying}`` is the first underlying with
#: stored option chains.
PAGE_READS: dict[str, tuple[str, ...]] = {
    "options": (
        "/api/options/underlyings?limit=500&offset=0",
        "/api/options/strategies",
        "/api/options/structures",
        "/api/options/chains/{underlying}",
        "/api/options/covered-calls",
    ),
    "engine": (
        "/api/stream/status",
        "/api/stream/engine-books",
        "/api/risk/intraday?limit=1",
    ),
}

#: One read: the path in, its JSON answer out.
Fetch = Callable[[str], object]


@dataclass(frozen=True)
class ReadTiming:
    path: str
    samples: int
    errors: int
    p50_ms: float
    p95_ms: float

    @property
    def over(self) -> bool:
        return self.p95_ms > BUDGET_MS


def http_fetch(base_url: str, token: str | None, timeout: float = 30.0) -> Fetch:
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    def fetch(path: str) -> object:
        req = urllib.request.Request(base_url.rstrip("/") + path, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())

    return fetch


def page_paths(page: str, fetch: Fetch) -> tuple[list[str], list[str]]:
    """The page's reads with ``{underlying}`` filled in, and the reads left
    out because no option chain is stored."""
    paths = PAGE_READS[page]
    if not any("{underlying}" in p for p in paths):
        return list(paths), []
    answer = fetch("/api/options/underlyings?limit=1&offset=0")
    items = answer.get("items") if isinstance(answer, dict) else None
    if not items:
        return [p for p in paths if "{underlying}" not in p], [
            p for p in paths if "{underlying}" in p
        ]
    name = urllib.parse.quote(str(items[0]["underlying"]), safe="")
    return [p.replace("{underlying}", name) for p in paths], []


def time_reads(
    paths: Sequence[str],
    fetch: Fetch,
    *,
    times: int,
    clock: Callable[[], float] = time.perf_counter,
) -> list[ReadTiming]:
    """Ask for each path ``times`` times, round by round."""
    took: dict[str, list[float]] = {p: [] for p in paths}
    errors = dict.fromkeys(paths, 0)
    for _ in range(times):
        for path in paths:
            started = clock()
            try:
                fetch(path)
            except (urllib.error.URLError, OSError, ValueError):
                errors[path] += 1
            else:
                took[path].append((clock() - started) * 1000.0)
    return [
        ReadTiming(
            path=path,
            samples=len(took[path]),
            errors=errors[path],
            p50_ms=round(percentile(took[path], 0.50), 1),
            p95_ms=round(percentile(took[path], 0.95), 1),
        )
        for path in paths
    ]


def main(argv: Sequence[str] | None = None, *, fetch: Fetch | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.page_reads", description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--token", default=None, help="API token (default: none)")
    parser.add_argument("--page", choices=sorted(PAGE_READS), action="append", default=None)
    parser.add_argument("--times", type=int, default=40, help="reads of each path")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    fetch = fetch or http_fetch(args.url, args.token)
    out: dict[str, list[ReadTiming]] = {}
    for page in args.page or sorted(PAGE_READS):
        paths, skipped = page_paths(page, fetch)
        for path in skipped:
            print(f"skipped {path}: no option chain is stored", file=sys.stderr)
        out[page] = time_reads(paths, fetch, times=max(1, args.times))
    if args.json:
        print(json.dumps({page: [asdict(r) for r in rows] for page, rows in out.items()}))
    else:
        for page, rows in out.items():
            print(page)
            for r in rows:
                print(f"  p50 {r.p50_ms:>7} ms  p95 {r.p95_ms:>7} ms  {r.path}")
    for rows in out.values():
        for r in rows:
            if r.errors:
                print(f"error: {r.path} failed {r.errors} times", file=sys.stderr)
            if r.over:
                print(
                    f"warning: {r.path} p95 {r.p95_ms} ms is over the budget of {BUDGET_MS:.0f} ms",
                    file=sys.stderr,
                )
    return 1 if any(r.errors for rows in out.values() for r in rows) else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
