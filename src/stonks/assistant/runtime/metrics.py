"""The chat's Prometheus families for ``GET /metrics`` (CHAT-OBS-4).

Counters since the process started: turns by outcome, histograms of time
to first token, tokens per second and model load seconds, and how often a
turn was cut short (the answer at its token limit, or old history dropped
to fit the context). The queue depth is read when the page is scraped.
Figures only: no message text, no person.
"""

from __future__ import annotations

import bisect
import threading
from dataclasses import dataclass, field

from stonks.scheduling.metrics import (
    MetricFamily,
    Sample,
    histogram_family,
    render_prometheus,
)

#: Seconds to the first token (CHAT-PERF-14 targets 3 s median, 8 s p95).
TTFT_BOUNDS: tuple[float, ...] = (0.5, 1.0, 2.0, 3.0, 5.0, 8.0, 15.0, 30.0, 60.0)
#: Tokens per second of the answer.
TPS_BOUNDS: tuple[float, ...] = (2.0, 5.0, 10.0, 20.0, 30.0, 50.0, 80.0, 120.0)
#: Seconds the model took to load into memory.
LOAD_BOUNDS: tuple[float, ...] = (0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 40.0, 60.0, 120.0)

#: The kinds of cut a turn can have.
TRUNCATIONS: tuple[str, ...] = ("answer", "history")


@dataclass
class _Histogram:
    bounds: tuple[float, ...]
    counts: list[int] = field(default_factory=list[int])
    total: float = 0.0

    def __post_init__(self) -> None:
        self.counts = [0] * (len(self.bounds) + 1)

    def observe(self, value: float) -> None:
        self.counts[bisect.bisect_left(self.bounds, value)] += 1
        self.total += value


class TurnMetrics:
    """What finished turns add to ``/metrics``. Thread safe: turns finish on
    the runtime's loop, the scrape reads from a worker thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.turns: dict[str, int] = {}
        self.truncations: dict[str, int] = dict.fromkeys(TRUNCATIONS, 0)
        self._ttft = _Histogram(TTFT_BOUNDS)
        self._tps = _Histogram(TPS_BOUNDS)
        self._load = _Histogram(LOAD_BOUNDS)

    def record(
        self,
        outcome: str,
        *,
        ttft_seconds: float | None = None,
        tokens_per_second: float | None = None,
        load_seconds: float | None = None,
        answer_cut: bool = False,
        history_cut: bool = False,
    ) -> None:
        with self._lock:
            self.turns[outcome] = self.turns.get(outcome, 0) + 1
            if ttft_seconds is not None:
                self._ttft.observe(ttft_seconds)
            if tokens_per_second is not None:
                self._tps.observe(tokens_per_second)
            if load_seconds is not None:
                self._load.observe(load_seconds)
            if answer_cut:
                self.truncations["answer"] += 1
            if history_cut:
                self.truncations["history"] += 1

    def families(self, *, queue_depth: int | None = None) -> list[MetricFamily]:
        with self._lock:
            turns = dict(self.turns)
            cuts = dict(self.truncations)
            hists = [
                (h.bounds, list(h.counts), h.total) for h in (self._ttft, self._tps, self._load)
            ]
        (tb, tc, tt), (pb, pc, pt), (lb, lc, lt) = hists
        out = [
            MetricFamily(
                "stonks_assistant_turns_total",
                "Chat turns by how they ended, since the app started.",
                "counter",
                [Sample(n, {"outcome": k}) for k, n in sorted(turns.items())],
            ),
            histogram_family(
                "stonks_assistant_ttft_seconds",
                "Seconds from a turn's start to its first token.",
                bounds=tb,
                counts=tc,
                total=tt,
            ),
            histogram_family(
                "stonks_assistant_tokens_per_second",
                "Answer tokens per second of a turn.",
                bounds=pb,
                counts=pc,
                total=pt,
            ),
            histogram_family(
                "stonks_assistant_turn_model_load_seconds",
                "Seconds a turn waited for the model to load.",
                bounds=lb,
                counts=lc,
                total=lt,
            ),
            MetricFamily(
                "stonks_assistant_truncations_total",
                "Turns cut short: the answer at its token limit, or old history dropped.",
                "counter",
                [Sample(cuts[k], {"kind": k}) for k in TRUNCATIONS],
            ),
        ]
        if queue_depth is not None:
            out.append(
                MetricFamily(
                    "stonks_assistant_queue_depth",
                    "Chat messages waiting in a queue to start.",
                    "gauge",
                    [Sample(queue_depth)],
                )
            )
        return out

    def render(self, *, queue_depth: int | None = None) -> str:
        return render_prometheus(self.families(queue_depth=queue_depth))
