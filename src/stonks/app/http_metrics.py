"""Request metrics of the API process: the four golden signals per route
group (REQ-API-OPS-2, REQ-OPS-OBS-6, REQ-QUAL-OBS-4).

:class:`HttpMetrics` counts every finished request by its route **template**
(``/api/jobs/{job_id}``, never the raw path, which holds ids), so the labels
stay bounded. A route group is the first part of the path after ``/api/``.

- rate: ``stonks_http_requests_total{group,method,route,status}``
- errors: ``stonks_http_errors_total{group,status_class}`` (4xx and 5xx)
- latency: the histogram ``stonks_http_request_duration_seconds`` per route
  and status class, and ``stonks_http_latency_recent_seconds`` with the p50
  and p95 of each group over the last five minutes
- saturation: requests in progress, open streams, and per job lane the work
  waiting for the lock and how long the oldest has waited

In memory: a restart starts the counters at zero, as Prometheus expects. An
event stream counts as a request but stays out of the latency, because its
duration is how long the page was open.
"""

from __future__ import annotations

import math
import threading
import time
from bisect import bisect_left
from collections import defaultdict, deque
from collections.abc import Callable, Mapping, Sequence

from stonks.scheduling.metrics import (
    MetricFamily,
    Sample,
    histogram_family,
    merge_families,
    render_prometheus,
)

__all__ = ["CONSOLE", "UNMATCHED", "HttpMetrics", "route_group"]

#: The label of a request no route took.
UNMATCHED = "unmatched"
#: The label of the built console's files and pages.
CONSOLE = "console"

_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
#: Upper bounds in seconds. 0.1, 0.15 and 0.5 are the latency targets.
BUCKETS: tuple[float, ...] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1, 2.5, 5, 10, 30)
QUANTILES: tuple[float, ...] = (0.5, 0.95)
#: Recent latencies kept per group, so a busy group cannot grow unbounded.
_RECENT_MAX = 5000
#: Kept times of 429 answers, for the spike alert.
_LIMITED_MAX = 50_000


def route_group(template: str) -> str:
    """``lab`` for ``/api/lab/runs/{run_id}``."""
    parts = [p for p in template.split("/") if p]
    if parts and parts[0] == "api":
        parts = parts[1:]
    return parts[0] if parts else CONSOLE


def _quantile(ordered: Sequence[float], q: float) -> float:
    pos = (len(ordered) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


class _Histogram:
    def __init__(self) -> None:
        self.counts = [0] * (len(BUCKETS) + 1)
        self.total = 0.0

    def add(self, seconds: float) -> None:
        self.counts[bisect_left(BUCKETS, seconds)] += 1
        self.total += seconds


class HttpMetrics:
    """Thread safe: the API observes on its event loop, a scrape renders on
    a worker thread."""

    def __init__(
        self, *, clock: Callable[[], float] = time.time, window_seconds: float = 300.0
    ) -> None:
        self._clock = clock
        self._window = window_seconds
        self._guard = threading.Lock()
        self._requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self._errors: dict[tuple[str, str], int] = defaultdict(int)
        self._latency: dict[tuple[str, str, str], _Histogram] = defaultdict(_Histogram)
        self._recent: dict[str, deque[tuple[float, float]]] = defaultdict(
            lambda: deque(maxlen=_RECENT_MAX)
        )
        self._limited: deque[float] = deque(maxlen=_LIMITED_MAX)

    def observe(
        self, method: str, route: str, status: int, seconds: float, *, stream: bool = False
    ) -> None:
        """Count one finished request."""
        method = method if method in _METHODS else "OTHER"
        group = route_group(route)
        status_class = f"{status // 100}xx"
        now = self._clock()
        with self._guard:
            self._requests[(method, route, status)] += 1
            if status >= 400:
                self._errors[(group, status_class)] += 1
            if status == 429:
                self._limited.append(now)
            if not stream:
                self._latency[(method, route, status_class)].add(seconds)
                self._recent[group].append((now, seconds))

    def limited_between(self, since: float, until: float) -> int:
        """429 answers in ``(since, until]`` (Unix seconds)."""
        with self._guard:
            return sum(1 for at in self._limited if since < at <= until)

    def render(
        self,
        *,
        in_progress: int = 0,
        streams: int = 0,
        lanes: Mapping[str, tuple[int, float]] | None = None,
    ) -> str:
        """Prometheus text. ``lanes`` maps a job lane to the work waiting for
        it and the seconds the oldest has waited."""
        return render_prometheus([*self._traffic(), *_saturation(in_progress, streams, lanes)])

    def _traffic(self) -> list[MetricFamily]:
        cutoff = self._clock() - self._window
        with self._guard:
            requests = sorted(self._requests.items())
            errors = sorted(self._errors.items())
            latency = [(k, list(h.counts), h.total) for k, h in sorted(self._latency.items())]
            recent = {
                group: sorted(s for at, s in rows if at > cutoff)
                for group, rows in sorted(self._recent.items())
            }
        families = [
            MetricFamily(
                "stonks_http_requests_total",
                "HTTP requests answered, by route template and status.",
                "counter",
                [
                    Sample(
                        n,
                        {
                            "group": route_group(route),
                            "method": method,
                            "route": route,
                            "status": str(status),
                        },
                    )
                    for (method, route, status), n in requests
                ],
            ),
            MetricFamily(
                "stonks_http_errors_total",
                "HTTP error answers, by route group and status class.",
                "counter",
                [
                    Sample(n, {"group": group, "status_class": status_class})
                    for (group, status_class), n in errors
                ],
            ),
        ]
        families += merge_families(
            [
                histogram_family(
                    "stonks_http_request_duration_seconds",
                    "Time to answer an HTTP request, event streams left out.",
                    bounds=BUCKETS,
                    counts=counts,
                    total=total,
                    labels={
                        "group": route_group(route),
                        "method": method,
                        "route": route,
                        "status_class": status_class,
                    },
                )
            ]
            for (method, route, status_class), counts, total in latency
        )
        families.append(
            MetricFamily(
                "stonks_http_latency_recent_seconds",
                "Median and 95th percentile answer time of each route group, last 5 minutes.",
                "gauge",
                [
                    Sample(_quantile(rows, q), {"group": group, "quantile": str(q)})
                    for group, rows in recent.items()
                    if rows
                    for q in QUANTILES
                ],
            )
        )
        return families


def _saturation(
    in_progress: int, streams: int, lanes: Mapping[str, tuple[int, float]] | None
) -> list[MetricFamily]:
    waits = sorted((lanes or {}).items())
    return [
        MetricFamily(
            "stonks_http_requests_in_progress",
            "API requests being answered now, streams left out.",
            "gauge",
            [Sample(in_progress)],
        ),
        MetricFamily("stonks_http_streams_open", "Open event streams.", "gauge", [Sample(streams)]),
        MetricFamily(
            "stonks_lane_waiting",
            "Jobs and short writes waiting for each job lane's lock.",
            "gauge",
            [Sample(n, {"lane": lane}) for lane, (n, _) in waits],
        ),
        MetricFamily(
            "stonks_lane_oldest_wait_seconds",
            "How long the oldest work waiting for each job lane has waited.",
            "gauge",
            [Sample(seconds, {"lane": lane}) for lane, (_, seconds) in waits],
        ),
    ]
