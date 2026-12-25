"""The Studio rules benchmark (REQ-STRAT-LIM-9). The budgets warn and never
block (owner decision PERF), so this checks the benchmark measures what the
row says, at a size that runs quickly."""

from __future__ import annotations

from stonks.strategies.rules import validate_spec
from stonks.strategies.rules.spec import MAX_DEPTH, MAX_NODES, _shape
from tools.studio_bench import BenchReport, bounds_spec, main, run_bench


def test_the_bounds_spec_sits_at_every_bound():
    spec = validate_spec(bounds_spec())
    assert len(spec.indicators) == 32
    assert _shape(spec.entry) == (MAX_DEPTH, MAX_NODES)
    assert max(getattr(i, "period", 0) for i in spec.indicators) == 1000


def test_the_benchmark_times_validate_and_evaluate():
    report = run_bench(runs=2, tickers=2, days=3)
    assert report.runs == 2
    assert 0 < report.validate_p50_seconds <= report.validate_p95_seconds
    assert report.evaluations == 2 * 3
    assert report.evaluate_seconds > 0


def test_a_miss_warns_and_never_fails(capsys):
    slow = BenchReport(
        runs=1,
        validate_p50_seconds=3.0,
        validate_p95_seconds=3.0,
        tickers=20,
        days=252,
        evaluate_seconds=11.0,
        evaluations=5040,
        target_validate_p95_seconds=2.0,
        target_evaluate_seconds=10.0,
    )
    assert len(slow.warnings()) == 2
    assert main(["--runs", "1", "--tickers", "1", "--days", "2", "--json"]) == 0
    assert '"evaluations": 2' in capsys.readouterr().out
