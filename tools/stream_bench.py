"""Replay benchmark for the bar builder (REQ-ADV-STREAM-19).

Plays a synthetic recording of ``--tps`` ticks per second over ``--tickers``
symbols for ``--minutes`` minutes through the real
:class:`~stonks.streaming.runner.StreamRunner` (bar builder, health, bar
subscribers) on a fake clock, as a replay does. No network, no lake.

    uv run python -m tools.stream_bench [--tps 2000 --tickers 500 --minutes 3]

It measures two things:

- **Throughput**: ticks the runner handles per wall-clock second. The
  target is ``--tps`` (the feed must not fall behind).
- **Bar delay**: for each 1m bar, the replay clock when the bar came out
  minus the end of its minute. The target is 2 s at the 95th percentile.

A miss prints ``WARN`` and still exits 0: the owner accepted these budgets
on the home PC, and a regression warns without blocking a release
(decision ADV12). ``--json`` prints the report as JSON.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

import numpy as np

from stonks.core.clock import FakeClock
from stonks.core.stream import StreamBar, StreamEvent, TradeTick
from stonks.streaming.base import StreamContext, StreamingSource
from stonks.streaming.runner import StreamRunner
from stonks.streaming.settings import StreamingSettings

START = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
TARGET_TPS = 2000
TARGET_P95_SECONDS = 2.0


@dataclass(frozen=True)
class BenchReport:
    ticks: int
    tickers: int
    minutes: int
    wall_seconds: float
    ticks_per_second: float
    bars: int
    delay_p50_seconds: float
    delay_p95_seconds: float
    delay_max_seconds: float
    target_tps: int
    target_p95_seconds: float

    @property
    def throughput_ok(self) -> bool:
        return self.ticks_per_second >= self.target_tps

    @property
    def delay_ok(self) -> bool:
        return self.delay_p95_seconds <= self.target_p95_seconds

    def warnings(self) -> list[str]:
        out: list[str] = []
        if not self.throughput_ok:
            out.append(
                f"throughput {self.ticks_per_second:,.0f} ticks/s is under "
                f"the {self.target_tps:,} target"
            )
        if not self.delay_ok:
            out.append(
                f"p95 bar delay {self.delay_p95_seconds:.3f} s is over "
                f"the {self.target_p95_seconds:g} s target"
            )
        return out


class SyntheticSource(StreamingSource):
    """``tps`` trades per second, spread evenly over ``tickers`` in random
    order, driving the fake clock like a replay."""

    source_id = "bench"
    finite = True

    def __init__(
        self, clock: FakeClock, tickers: Sequence[str], *, tps: int, minutes: int, seed: int = 7
    ):
        self.clock = clock
        self.tickers = list(tickers)
        self.tps = tps
        self.minutes = minutes
        self.rng = random.Random(seed)
        self.sent = 0

    @classmethod
    def from_settings(cls, ctx: StreamContext):  # pragma: no cover - not from settings
        raise NotImplementedError

    def stream(self, tickers: Sequence[str]) -> Iterator[StreamEvent]:
        step = 1.0 / self.tps
        price = dict.fromkeys(self.tickers, 100.0)
        total = self.tps * 60 * self.minutes
        for i in range(total):
            when = START + timedelta(seconds=i * step)
            ticker = self.tickers[i % len(self.tickers)] if i % 7 else self.rng.choice(self.tickers)
            price[ticker] *= 1.0 + self.rng.uniform(-0.0005, 0.0005)
            self.clock.set(when)
            self.sent += 1
            yield TradeTick(ticker, when, price[ticker], 1, "bench")

    def close(self) -> None:
        pass


def run_bench(
    *, tps: int = TARGET_TPS, tickers: int = 500, minutes: int = 3, seed: int = 7
) -> BenchReport:
    names = [f"B{i:04d}.US" for i in range(tickers)]
    clock = FakeClock(START)
    source = SyntheticSource(clock, names, tps=tps, minutes=minutes, seed=seed)
    cfg = StreamingSettings(tickers=names, max_symbols=max(tickers, 1), backfill=False)
    delays: list[float] = []

    def on_bar(bar: StreamBar) -> None:
        end = bar.timestamp + bar.interval.to_timedelta()
        delays.append((clock.now() - end).total_seconds())

    runner = StreamRunner(source, cfg, clock=clock, bar_subscribers=[on_bar])
    began = time.perf_counter()
    runner.run()
    wall = time.perf_counter() - began
    # the last minute's bars come out when the replay ends, before their
    # minute is over: they are not live closes, so they do not count
    live = [d for d in delays if d >= 0] or [0.0]
    arr = np.asarray(live)
    return BenchReport(
        ticks=source.sent,
        tickers=tickers,
        minutes=minutes,
        wall_seconds=round(wall, 3),
        ticks_per_second=round(source.sent / wall, 1) if wall > 0 else float("inf"),
        bars=len(delays),
        delay_p50_seconds=round(float(np.percentile(arr, 50)), 3),
        delay_p95_seconds=round(float(np.percentile(arr, 95)), 3),
        delay_max_seconds=round(float(arr.max()), 3),
        target_tps=TARGET_TPS,
        target_p95_seconds=TARGET_P95_SECONDS,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.stream_bench")
    parser.add_argument("--tps", type=int, default=TARGET_TPS)
    parser.add_argument("--tickers", type=int, default=500)
    parser.add_argument("--minutes", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = run_bench(tps=args.tps, tickers=args.tickers, minutes=args.minutes)
    if args.json:
        print(json.dumps({**asdict(report), "warnings": report.warnings()}, indent=2))
    else:
        print(
            f"{report.ticks:,} ticks over {report.tickers} tickers in "
            f"{report.wall_seconds:.2f} s: {report.ticks_per_second:,.0f} ticks/s "
            f"(target {report.target_tps:,})"
        )
        print(
            f"{report.bars} bars, delay after the minute end: p50 "
            f"{report.delay_p50_seconds:.3f} s, p95 {report.delay_p95_seconds:.3f} s, "
            f"max {report.delay_max_seconds:.3f} s (target p95 {report.target_p95_seconds:g} s)"
        )
    for line in report.warnings():
        print(f"WARN {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
