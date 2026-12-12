"""The bar builder replay benchmark (REQ-ADV-STREAM-19). The budget itself
warns and never blocks (decision ADV12), so this checks the benchmark
measures what the row says, at a size that runs quickly."""

from __future__ import annotations

from tools.stream_bench import BenchReport, main, run_bench


def test_the_benchmark_reports_throughput_and_bar_delay():
    report = run_bench(tps=400, tickers=40, minutes=2)
    assert report.ticks == 400 * 120
    assert report.tickers == 40
    assert report.bars >= 40  # the first minute closes live for every ticker
    assert report.ticks_per_second > 0
    # 10 ticks/s per ticker: a bar closes on its ticker's first tick of the
    # next minute, well inside the 2 s target
    assert 0 <= report.delay_p50_seconds <= report.delay_p95_seconds <= 2.0
    assert report.delay_ok


def test_a_miss_warns_and_never_fails():
    slow = BenchReport(
        ticks=10,
        tickers=1,
        minutes=1,
        wall_seconds=1.0,
        ticks_per_second=10.0,
        bars=1,
        delay_p50_seconds=3.0,
        delay_p95_seconds=3.0,
        delay_max_seconds=3.0,
        target_tps=2000,
        target_p95_seconds=2.0,
    )
    assert len(slow.warnings()) == 2
    assert main(["--tps", "100", "--tickers", "5", "--minutes", "2", "--json"]) == 0
