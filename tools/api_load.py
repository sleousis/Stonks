"""Light API load: a few clients read common console pages for a while and
report latency percentiles (roadmap 14.10, docs/capacity.md).

    uv run python -m tools.api_load --url http://127.0.0.1:8000 --token $STONKS_API_TOKEN
    uv run python -m tools.api_load --clients 4 --seconds 20 --json
    uv run python -m tools.api_load --clients 20 --token $ALICE --token $BOB

With several ``--token`` values the clients take turns, so the load comes
from several people. ``tools/bench_api.py`` signs 20 people in on a seeded
server and runs this load as them (REQ-QUAL-PERF-1).

Each client loops over :data:`DEFAULT_PATHS` with a short think time, like
a trader clicking around. Clients start at different moments and vary their
pause by half either way (seeded), because people do not click in step. Standard library only, so it runs anywhere.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace

#: Pages the console reads most: health, home, strategies, orders, ticks, jobs.
DEFAULT_PATHS: tuple[str, ...] = (
    "/api/health",
    "/api/portfolio",
    "/api/strategies?limit=50",
    "/api/orders?limit=50",
    "/api/ticks?limit=20",
    "/api/jobs?limit=20",
)


@dataclass(frozen=True)
class LoadResult:
    requests: int
    errors: int
    seconds: float
    requests_per_second: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    #: p95 of each path, to find the slow page.
    p95_ms_by_path: dict[str, float] = field(default_factory=dict)


def percentile(values: Sequence[float], q: float) -> float:
    """The ``q`` quantile (0..1) of ``values`` by linear interpolation."""
    if not values:
        return 0.0
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def summarize(latencies_ms: Sequence[float], errors: int, seconds: float) -> LoadResult:
    n = len(latencies_ms) + errors
    return LoadResult(
        requests=n,
        errors=errors,
        seconds=round(seconds, 2),
        requests_per_second=round(n / seconds, 1) if seconds > 0 else 0.0,
        p50_ms=round(percentile(latencies_ms, 0.50), 1),
        p95_ms=round(percentile(latencies_ms, 0.95), 1),
        p99_ms=round(percentile(latencies_ms, 0.99), 1),
        max_ms=round(max(latencies_ms, default=0.0), 1),
    )


def bearer(token: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"} if token else {}


def _fetcher(base_url: str, headers: Mapping[str, str], timeout: float) -> Callable[[str], None]:
    def fetch(path: str) -> None:
        req = urllib.request.Request(base_url.rstrip("/") + path, headers=dict(headers))
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()

    return fetch


def run_load(
    base_url: str,
    *,
    token: str | None = None,
    clients: int = 4,
    seconds: float = 20.0,
    think_seconds: float = 0.1,
    paths: Sequence[str] = DEFAULT_PATHS,
    timeout: float = 30.0,
    fetch: Callable[[str], None] | None = None,
    fetch_for: Callable[[int], Callable[[str], None]] | None = None,
    people: Sequence[Mapping[str, str]] = (),
    make_fetch: Callable[[str, Mapping[str, str], float], Callable[[str], None]] = _fetcher,
    pace_seconds: float | None = None,
    pace_jitter: float = 0.0,
) -> LoadResult:
    """Run ``clients`` threads for ``seconds`` and summarize their latencies.

    ``people`` holds the request headers of each signed-in person. Client
    ``k`` reads as person ``k`` (they wrap round). Without it every client
    sends ``token``. ``fetch_for(k)`` gives client ``k`` its own fetch instead.
    ``pace_seconds`` starts each client's requests that far apart, whatever
    they take, instead of the think time: a steady rate. ``pace_jitter``
    (0 to 1) varies each gap by up to that share either way, so the clients
    sometimes meet, as people do. The seed is fixed."""
    headers = list(people) or [bearer(token)]
    fetchers = [fetch] if fetch else [make_fetch(base_url, h, timeout) for h in headers]
    latencies: list[tuple[str, float]] = []
    errors = [0]
    lock = threading.Lock()
    deadline = time.monotonic() + seconds

    def client(offset: int) -> None:
        i = offset
        read = fetch_for(offset) if fetch_for is not None else fetchers[offset % len(fetchers)]
        pauses = random.Random(offset)
        due = time.monotonic()
        if pace_seconds:  # spread the clients over one interval
            due += pace_seconds * offset / clients
            time.sleep(pace_seconds * offset / clients)
        else:
            time.sleep(pauses.uniform(0.0, min(think_seconds, seconds)))
        while time.monotonic() < deadline:
            path = paths[i % len(paths)]
            i += 1
            started = time.perf_counter()
            try:
                read(path)
            except (urllib.error.URLError, OSError, ValueError):
                with lock:
                    errors[0] += 1
            else:
                with lock:
                    latencies.append((path, (time.perf_counter() - started) * 1000.0))
            if pace_seconds:
                # A late client starts at once, and does not catch up in a burst.
                gap = pace_seconds * pauses.uniform(1 - pace_jitter, 1 + pace_jitter)
                due = max(due + gap, time.monotonic())
                time.sleep(max(0.0, min(due, deadline) - time.monotonic()))
            elif think_seconds:
                time.sleep(think_seconds * pauses.uniform(0.5, 1.5))

    started = time.monotonic()
    threads = [threading.Thread(target=client, args=(k,), daemon=True) for k in range(clients)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    result = summarize([ms for _, ms in latencies], errors[0], time.monotonic() - started)
    by_path = {
        path: round(percentile([ms for p, ms in latencies if p == path], 0.95), 1) for path in paths
    }
    return replace(result, p95_ms_by_path=by_path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.api_load", description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--token", action="append", default=None, help="API token (repeat for several people)"
    )
    parser.add_argument("--clients", type=int, default=4)
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--think", type=float, default=0.1, help="pause between requests (s)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    result = run_load(
        args.url,
        people=[bearer(t) for t in args.token or ()],
        clients=args.clients,
        seconds=args.seconds,
        think_seconds=args.think,
    )
    if args.json:
        print(json.dumps(asdict(result)))
    else:
        print(
            f"{result.requests} requests ({result.errors} errors) in {result.seconds} s, "
            f"{result.requests_per_second}/s; p50 {result.p50_ms} ms, p95 {result.p95_ms} ms, "
            f"p99 {result.p99_ms} ms, max {result.max_ms} ms"
        )
    return 0 if result.errors == 0 else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
