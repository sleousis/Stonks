"""Speed benchmark for Studio rules (REQ-STRAT-LIM-9).

    uv run python -m tools.studio_bench [--runs 10 --tickers 20 --days 252 --json]

It measures two things on synthetic sample data, no lake and no server:

- **Validate**: a rule validate on sample data (the spec check plus the
  smoke run the Studio's Check button does), repeated ``--runs`` times.
  The target is 2 s at the 95th percentile.
- **Evaluate**: a spec at the bounds of REQ-STRAT-STUDIO-3 (32 indicators,
  256 condition nodes, depth 16, a 1000 bar average) scores ``--tickers``
  tickers on each of ``--days`` daily bars and decides once a day. The
  target is 10 s for one year of 20 tickers.

A miss prints ``WARN`` and still exits 0: the owner accepted these budgets
on the home PC, and a regression warns without blocking a release
(decision PERF). ``--json`` prints the report as JSON.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from stonks.core.types import Portfolio
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules import validate_spec
from stonks.strategies.rules.sample import SampleLake, synthetic_bars
from stonks.strategies.rules.spec import MAX_DEPTH, MAX_NODES, MAX_PERIOD, _shape

TARGET_VALIDATE_P95_SECONDS = 2.0
TARGET_EVALUATE_SECONDS = 10.0

_KINDS: list[tuple[str, int]] = [
    ("sma", MAX_PERIOD),
    ("sma", 200),
    ("ema", 50),
    ("rsi", 14),
    ("roc", 63),
    ("zscore", 20),
    ("atr", 14),
    ("donchian_high", 55),
    ("donchian_low", 20),
    ("efficiency_ratio", 10),
    ("kama", 10),
]


def bounds_spec() -> dict[str, Any]:
    """A valid spec at the bounds: 32 indicators, 256 nodes, depth 16."""
    indicators: list[dict[str, Any]] = [{"id": "close", "kind": "close"}]
    for i in range(31):
        kind, period = _KINDS[i % len(_KINDS)]
        period = period if i < len(_KINDS) else max(2, period // 2 + i)
        indicators.append({"id": f"i{i}", "kind": kind, "period": min(period, MAX_PERIOD)})
    ids = [ind["id"] for ind in indicators]

    def compare(n: int) -> dict[str, Any]:
        left = ids[1 + n % 31]
        if n % 3 == 0:
            right: dict[str, Any] = {"type": "constant", "value": 0.0}
        else:
            right = {"type": "indicator", "id": ids[(n * 7) % 32]}
        return {
            "type": "compare",
            "left": {"type": "indicator", "id": left},
            "op": ("<", ">", "crosses_above", ">=")[n % 4],
            "right": right,
        }

    # a chain of 14 "not" over one comparison: depth 16 under the root
    chain: dict[str, Any] = compare(0)
    for _ in range(MAX_DEPTH - 2):
        chain = {"type": "not", "condition": chain}
    groups = [
        {"type": "any", "conditions": [compare(g * 14 + k + 1) for k in range(14)]}
        for g in range(16)
    ]
    entry = {"type": "any", "conditions": [chain, *groups]}
    spec = {
        "version": 1,
        "name": "bounds",
        "indicators": indicators,
        "entry": entry,
        "rank": {"by": "i3"},
        "sizing": {"max_positions": 10},
    }
    parsed = validate_spec(spec)
    depth, nodes = _shape(parsed.entry)
    assert (len(parsed.indicators), depth, nodes) == (32, MAX_DEPTH, MAX_NODES)
    return spec


@dataclass(frozen=True)
class BenchReport:
    runs: int
    validate_p50_seconds: float
    validate_p95_seconds: float
    tickers: int
    days: int
    evaluate_seconds: float
    evaluations: int
    target_validate_p95_seconds: float
    target_evaluate_seconds: float

    @property
    def validate_ok(self) -> bool:
        return self.validate_p95_seconds <= self.target_validate_p95_seconds

    @property
    def evaluate_ok(self) -> bool:
        return self.evaluate_seconds <= self.target_evaluate_seconds

    def warnings(self) -> list[str]:
        out: list[str] = []
        if not self.validate_ok:
            out.append(
                f"validate p95 {self.validate_p95_seconds:.3f} s is over "
                f"the {self.target_validate_p95_seconds:g} s target"
            )
        if not self.evaluate_ok:
            out.append(
                f"evaluating {self.tickers} tickers over {self.days} days took "
                f"{self.evaluate_seconds:.2f} s, over the {self.target_evaluate_seconds:g} s target"
            )
        return out


def time_validate(spec: dict[str, Any], runs: int) -> list[float]:
    """Seconds per rule validate on sample data, as the Studio runs it."""
    from stonks.app.studio import _smoke_sample

    times: list[float] = []
    for _ in range(runs):
        began = time.perf_counter()
        validate_spec(spec)
        check, _detail = _smoke_sample(lambda: RuleStrategy({"spec": spec}))
        times.append(time.perf_counter() - began)
        if not check.ok:
            raise RuntimeError(f"the smoke run failed: {check.errors}")
    return times


def time_evaluate(spec: dict[str, Any], *, tickers: int, days: int) -> tuple[float, int]:
    """(seconds, estimate_return calls) to score ``tickers`` on each of the
    last ``days`` daily bars and decide once per day."""
    history = MAX_PERIOD + days + 50
    frames = {f"B{i:02d}.US": synthetic_bars(history, seed=i + 1) for i in range(tickers)}
    lake = SampleLake(frames)
    strategy = RuleStrategy({"spec": spec})
    stamps = next(iter(frames.values()))["timestamp"].iloc[-days:]
    portfolio = Portfolio(cash=100_000.0)
    calls = 0
    began = time.perf_counter()
    for stamp in stamps:
        at = stamp.to_pydatetime()
        picks: list[tuple[float, str]] = []
        for ticker in frames:
            score = strategy.estimate_return(ticker, at, lake)
            calls += 1
            if score is not None:
                picks.append((score, ticker))
        prices = {t: float(f["close"].iloc[-1]) for t, f in frames.items()}
        strategy.decide(picks, portfolio, prices, at)
    return time.perf_counter() - began, calls


def run_bench(*, runs: int = 10, tickers: int = 20, days: int = 252) -> BenchReport:
    spec = bounds_spec()
    validate = np.asarray(time_validate(spec, runs))
    seconds, calls = time_evaluate(spec, tickers=tickers, days=days)
    return BenchReport(
        runs=runs,
        validate_p50_seconds=round(float(np.percentile(validate, 50)), 4),
        validate_p95_seconds=round(float(np.percentile(validate, 95)), 4),
        tickers=tickers,
        days=days,
        evaluate_seconds=round(seconds, 3),
        evaluations=calls,
        target_validate_p95_seconds=TARGET_VALIDATE_P95_SECONDS,
        target_evaluate_seconds=TARGET_EVALUATE_SECONDS,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--tickers", type=int, default=20)
    parser.add_argument("--days", type=int, default=252)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = run_bench(runs=args.runs, tickers=args.tickers, days=args.days)
    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(
            f"validate p50 {report.validate_p50_seconds:.3f} s, "
            f"p95 {report.validate_p95_seconds:.3f} s over {report.runs} runs"
        )
        print(
            f"evaluate {report.tickers} tickers x {report.days} days: "
            f"{report.evaluate_seconds:.2f} s ({report.evaluations} calls)"
        )
    for warning in report.warnings():
        print(f"WARN {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
